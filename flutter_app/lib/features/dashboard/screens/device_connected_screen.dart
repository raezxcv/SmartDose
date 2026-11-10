import 'dart:async';
import 'package:flutter/material.dart';
import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:firebase_auth/firebase_auth.dart';
import 'package:lucide_icons_flutter/lucide_icons.dart';
import 'package:intl/intl.dart';
import 'package:smartdose/services/hardware_service.dart';
import 'package:qr_flutter/qr_flutter.dart';
import 'package:smartdose/shared/widgets/dispenser_code_dialog.dart';
import '../../pairing/screens/connect_patient_screen.dart';
import '../../pairing/services/pairing_service.dart';

typedef DeviceIdReader = Future<String?> Function(String patientUid);
typedef DeviceStatusWatcher = Stream<Map<String, dynamic>?> Function(
    String deviceId);

class DeviceConnectedScreen extends StatefulWidget {
  final String? patientUid;
  final DeviceIdReader? readDeviceId;
  final DeviceStatusWatcher? watchDevice;
  final String? Function()? currentUserUid;
  final Duration loadTimeout;

  const DeviceConnectedScreen({
    super.key,
    this.patientUid,
    this.readDeviceId,
    this.watchDevice,
    this.currentUserUid,
    this.loadTimeout = const Duration(seconds: 12),
  });

  @override
  State<DeviceConnectedScreen> createState() => _DeviceConnectedScreenState();
}

class _DeviceConnectedScreenState extends State<DeviceConnectedScreen> {
  final PairingService _pairingService = PairingService();
  String? get _targetUid =>
      widget.patientUid ??
      (widget.currentUserUid != null
          ? widget.currentUserUid!()
          : FirebaseAuth.instance.currentUser?.uid);
  Map<String, dynamic>? _deviceData;
  String? _deviceId;
  bool _loading = true;
  StreamSubscription? _deviceSubscription;
  bool _sendingControl = false;
  Timer? _statusTimer;
  Timer? _loadTimer;
  int _listenGeneration = 0;
  String? _loadErrorTitle;
  String? _loadErrorMessage;

  Future<void> _sendDeviceCommand(String type) async {
    final patientUid = _targetUid;
    if (_sendingControl || _deviceId == null || patientUid == null) {
      return;
    }
    setState(() => _sendingControl = true);
    try {
      await HardwareService.instance.sendCommand(
          deviceId: _deviceId!, expectedPatientUid: patientUid, type: type);
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text(type == 'sync'
                ? 'ESP32 confirmed data sync.'
                : 'ESP32 acknowledged the restart. Reconnecting shortly.'),
            backgroundColor: const Color(0xFF00A36C),
          ),
        );
      }
    } catch (error) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
              content: Text('$error'), backgroundColor: Colors.red.shade700),
        );
      }
    } finally {
      if (mounted) setState(() => _sendingControl = false);
    }
  }

  @override
  void initState() {
    super.initState();
    _listenToDevice();
    _statusTimer = Timer.periodic(const Duration(seconds: 15), (_) {
      if (mounted) setState(() {});
    });
  }

  @override
  void didUpdateWidget(DeviceConnectedScreen oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.patientUid != widget.patientUid) _refresh();
  }

  @override
  void dispose() {
    _listenGeneration++;
    _deviceSubscription?.cancel();
    _statusTimer?.cancel();
    _loadTimer?.cancel();
    super.dispose();
  }

  Future<void> _listenToDevice() async {
    final generation = ++_listenGeneration;
    _loadTimer?.cancel();
    final previousSubscription = _deviceSubscription;
    _deviceSubscription = null;
    unawaited(previousSubscription?.cancel());
    if (!mounted || generation != _listenGeneration) return;
    setState(() {
      _loading = true;
      _deviceId = null;
      _deviceData = null;
      _loadErrorTitle = null;
      _loadErrorMessage = null;
    });
    _loadTimer = Timer(widget.loadTimeout, () {
      _failDeviceLoad(
        generation,
        'Device status is taking too long',
        'Check your phone\'s internet connection, then tap Retry.',
      );
    });
    if (!mounted) return;
    final uid = _targetUid;
    if (uid == null || uid.isEmpty) {
      _failDeviceLoad(generation, 'Sign in required',
          'Sign in as the patient or their connected caregiver to view this dispenser.');
      return;
    }
    try {
      final deviceId = await (widget.readDeviceId?.call(uid) ??
          FirebaseFirestore.instance
              .collection('users')
              .doc(uid)
              .get(const GetOptions(source: Source.server))
              .then((doc) => doc.data()?['deviceId'] as String?));
      if (!mounted || generation != _listenGeneration || _targetUid != uid) {
        return;
      }
      if (deviceId == null || deviceId.trim().isEmpty) {
        _loadTimer?.cancel();
        setState(() => _loading = false);
        return;
      }

      final cleanId = deviceId.trim();
      setState(() => _deviceId = cleanId);
      final stream = widget.watchDevice?.call(cleanId) ??
          FirebaseFirestore.instance
              .collection('devices')
              .doc(cleanId)
              .snapshots()
              .map((doc) => doc.data());
      final subscription = stream.listen(
          (data) {
            if (!mounted ||
                generation != _listenGeneration ||
                _targetUid != uid) {
              return;
            }
            if (data == null) {
              _failDeviceLoad(generation, 'Dispenser record not found',
                  'The linked dispenser $cleanId has no device record. Check its connection or reconnect it to your patient account.');
              return;
            }
            _loadTimer?.cancel();
            setState(() {
              _deviceData = data;
              _loading = false;
              _loadErrorTitle = null;
              _loadErrorMessage = null;
            });
          },
          onError: (Object error) => _handleDeviceLoadError(generation, error),
          onDone: () {
            if (mounted && generation == _listenGeneration) {
              _failDeviceLoad(generation, 'Device updates disconnected',
                  'Could not keep the device status connection open. Tap Retry to reconnect.');
            }
          });
      if (!mounted || generation != _listenGeneration) {
        await subscription.cancel();
      } else {
        _deviceSubscription = subscription;
      }
    } catch (error) {
      _handleDeviceLoadError(generation, error);
    }
  }

  void _handleDeviceLoadError(int generation, Object error) {
    if (error is FirebaseException && error.code == 'permission-denied') {
      _failDeviceLoad(generation, 'Device access unavailable',
          'Sign in again and check that the patient has accepted your caregiver connection.');
    } else if (error is FirebaseException && error.code == 'unauthenticated') {
      _failDeviceLoad(generation, 'Sign in required',
          'Sign in again to view your connected dispenser.');
    } else {
      _failDeviceLoad(generation, 'Could not load device status',
          'Check your phone\'s internet connection, then tap Retry.');
    }
  }

  void _failDeviceLoad(int generation, String title, String message) {
    if (!mounted || generation != _listenGeneration) return;
    _listenGeneration++;
    _loadTimer?.cancel();
    _deviceSubscription?.cancel();
    _deviceSubscription = null;
    setState(() {
      _loading = false;
      _deviceData = null;
      _deviceId = null;
      _loadErrorTitle = title;
      _loadErrorMessage = message;
    });
  }

  Future<void> _refresh() async {
    await _listenToDevice();
  }

  Widget _buildDeviceLoadError(BuildContext context) {
    final theme = Theme.of(context);
    return Center(
      child: SingleChildScrollView(
        padding: const EdgeInsets.all(28),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Icon(Icons.cloud_off_rounded,
                size: 48,
                color: theme.colorScheme.onSurface.withValues(alpha: 0.6)),
            const SizedBox(height: 18),
            Text(_loadErrorTitle!,
                textAlign: TextAlign.center,
                style:
                    const TextStyle(fontSize: 20, fontWeight: FontWeight.bold)),
            const SizedBox(height: 10),
            Text(_loadErrorMessage ?? '',
                textAlign: TextAlign.center,
                style: const TextStyle(fontSize: 14, height: 1.5)),
            const SizedBox(height: 22),
            FilledButton.icon(
              onPressed: _refresh,
              icon: const Icon(Icons.refresh_rounded),
              label: const Text('Retry'),
              style: FilledButton.styleFrom(
                  backgroundColor: const Color(0xFF00A36C)),
            ),
          ],
        ),
      ),
    );
  }

  Future<void> _connectDeviceId(String deviceId, {String? pairingCode}) async {
    if (pairingCode == null) {
      _showManualDeviceConnectDialog(deviceId: deviceId);
      return;
    }
    final uid = _targetUid;
    if (uid == null || !mounted) return;
    setState(() => _loading = true);
    try {
      final userDoc = await FirebaseFirestore.instance
          .collection('users')
          .doc(uid)
          .get(const GetOptions(source: Source.server))
          .timeout(widget.loadTimeout);
      if (!mounted || uid != _targetUid) return;
      final userName = userDoc.data()?['name'] as String? ?? 'Patient';
      await _pairingService.linkDeviceToPatient(
        deviceId: deviceId,
        patientUid: uid,
        patientName: userName,
        pairingCode: pairingCode,
      );
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text('Connected to SmartDose Dispenser $deviceId!'),
            backgroundColor: const Color(0xFF00A36C),
          ),
        );
      }
      await _refresh();
    } catch (e) {
      if (mounted) {
        setState(() => _loading = false);
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text(PairingService.describeDeviceConnectionError(e)),
            backgroundColor: Colors.redAccent,
          ),
        );
      }
    }
  }

  void _showManualDeviceConnectDialog({String? deviceId}) async {
    final input = await requestDispenserCode(context, deviceId: deviceId);
    if (input != null && mounted) {
      await _connectDeviceId(input.deviceId, pairingCode: input.pin);
    }
  }

  void _showDeviceQrModal() {
    if (_deviceId == null) return;
    final payload = PairingService.generateDeviceQrPayload(_deviceId!);
    showModalBottomSheet(
      context: context,
      shape: const RoundedRectangleBorder(
        borderRadius: BorderRadius.vertical(top: Radius.circular(28)),
      ),
      builder: (ctx) => Padding(
        padding: const EdgeInsets.all(28.0),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Container(
              width: 40,
              height: 4,
              decoration: BoxDecoration(
                  color: Colors.grey[300],
                  borderRadius: BorderRadius.circular(2)),
            ),
            const SizedBox(height: 20),
            Text(
              'SmartDose Device QR',
              style: TextStyle(
                  fontSize: 20,
                  fontWeight: FontWeight.bold,
                  color: Theme.of(context).colorScheme.onSurface),
            ),
            const SizedBox(height: 6),
            Text(
              'ID: $_deviceId',
              style: const TextStyle(
                  fontSize: 15,
                  fontFamily: 'monospace',
                  fontWeight: FontWeight.bold,
                  color: Color(0xFF00A36C)),
            ),
            const SizedBox(height: 20),
            Container(
              padding: const EdgeInsets.all(16),
              decoration: BoxDecoration(
                color: Colors.white,
                borderRadius: BorderRadius.circular(20),
                border: Border.all(color: Colors.grey.shade300),
              ),
              child: QrImageView(
                data: payload,
                version: QrVersions.auto,
                size: 200,
                backgroundColor: Colors.white,
              ),
            ),
            const SizedBox(height: 16),
            Text(
              'Scan this QR code with another SmartDose mobile app to establish connectivity.',
              textAlign: TextAlign.center,
              style: TextStyle(
                  fontSize: 13,
                  color: Theme.of(context)
                      .colorScheme
                      .onSurface
                      .withValues(alpha: 0.65)),
            ),
            const SizedBox(height: 20),
          ],
        ),
      ),
    );
  }

  Widget _buildUnpairedState(BuildContext context) {
    final theme = Theme.of(context);
    final isDark = theme.brightness == Brightness.dark;
    final cardBg = theme.cardTheme.color ?? theme.colorScheme.surface;
    final primaryText = theme.colorScheme.onSurface;
    final secondaryText = primaryText.withValues(alpha: 0.65);
    const emerald = Color(0xFF00A36C);

    return SingleChildScrollView(
      padding: const EdgeInsets.symmetric(horizontal: 22, vertical: 20),
      child: Column(
        children: [
          Container(
            width: double.infinity,
            padding: const EdgeInsets.all(26),
            decoration: BoxDecoration(
              color: cardBg,
              borderRadius: BorderRadius.circular(28),
              boxShadow: [
                BoxShadow(
                  color: Colors.black.withValues(alpha: isDark ? 0.25 : 0.05),
                  blurRadius: 16,
                  offset: const Offset(0, 6),
                ),
              ],
            ),
            child: Column(
              children: [
                Container(
                  width: 72,
                  height: 72,
                  decoration: BoxDecoration(
                    color: isDark
                        ? const Color(0xFF132E23)
                        : const Color(0xFFE6F7F0),
                    shape: BoxShape.circle,
                  ),
                  child:
                      const Icon(LucideIcons.router, color: emerald, size: 36),
                ),
                const SizedBox(height: 18),
                Text(
                  'No Dispenser Connected',
                  style: TextStyle(
                    fontSize: 20,
                    fontWeight: FontWeight.bold,
                    color: primaryText,
                  ),
                ),
                const SizedBox(height: 8),
                Text(
                  'Link your SmartDose 10-compartment carousel dispenser using the QR code printed on the unit or by entering the device serial ID.',
                  textAlign: TextAlign.center,
                  style: TextStyle(
                    fontSize: 14,
                    color: secondaryText,
                    height: 1.45,
                  ),
                ),
                const SizedBox(height: 24),
                // Scan Device QR Button
                GestureDetector(
                  onTap: () async {
                    await Navigator.push(
                      context,
                      MaterialPageRoute(
                          builder: (_) =>
                              ConnectPatientScreen(patientUid: _targetUid)),
                    );
                    _refresh();
                  },
                  child: Container(
                    width: double.infinity,
                    height: 52,
                    decoration: BoxDecoration(
                      gradient: const LinearGradient(
                        colors: [Color(0xFF00A36C), Color(0xFF00C882)],
                      ),
                      borderRadius: BorderRadius.circular(26),
                      boxShadow: [
                        BoxShadow(
                          color: emerald.withValues(alpha: 0.35),
                          blurRadius: 14,
                          offset: const Offset(0, 5),
                        ),
                      ],
                    ),
                    child: const Row(
                      mainAxisAlignment: MainAxisAlignment.center,
                      children: [
                        Icon(LucideIcons.qrCode, color: Colors.white, size: 20),
                        SizedBox(width: 10),
                        Text(
                          'Scan Device QR Code',
                          style: TextStyle(
                            fontSize: 16,
                            fontWeight: FontWeight.bold,
                            color: Colors.white,
                          ),
                        ),
                      ],
                    ),
                  ),
                ),
                const SizedBox(height: 12),
                // Enter Serial ID Button
                SizedBox(
                  width: double.infinity,
                  height: 52,
                  child: OutlinedButton.icon(
                    onPressed: () => _showManualDeviceConnectDialog(),
                    icon: const Icon(Icons.keyboard_outlined,
                        color: emerald, size: 20),
                    label: const Text(
                      'Enter Device Serial ID',
                      style: TextStyle(
                          fontSize: 15,
                          fontWeight: FontWeight.bold,
                          color: emerald),
                    ),
                    style: OutlinedButton.styleFrom(
                      side: const BorderSide(color: emerald, width: 1.5),
                      shape: RoundedRectangleBorder(
                          borderRadius: BorderRadius.circular(26)),
                    ),
                  ),
                ),
                const SizedBox(height: 14),
                // Quick Demo Connect
                TextButton.icon(
                  onPressed: () => _connectDeviceId('SD-0124'),
                  icon: const Icon(Icons.bolt_rounded,
                      size: 16, color: Color(0xFFF59E0B)),
                  label: const Text(
                    'Connect dispenser SD-0124',
                    style: TextStyle(
                        fontSize: 13,
                        fontWeight: FontWeight.w600,
                        color: Color(0xFFF59E0B)),
                  ),
                ),
              ],
            ),
          ),
          const SizedBox(height: 20),
          // Info Card
          Container(
            width: double.infinity,
            padding: const EdgeInsets.all(20),
            decoration: BoxDecoration(
              color: cardBg,
              borderRadius: BorderRadius.circular(24),
              border: Border.all(
                color:
                    isDark ? const Color(0xFF27272A) : const Color(0xFFE5E7EB),
              ),
            ),
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  children: [
                    const Icon(Icons.info_outline_rounded,
                        color: emerald, size: 20),
                    const SizedBox(width: 8),
                    Text(
                      'Where is the QR code?',
                      style: TextStyle(
                        fontSize: 15,
                        fontWeight: FontWeight.bold,
                        color: primaryText,
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 10),
                Text(
                  '1. Check the QR sticker on the base or rear of your SmartDose dispenser.\n'
                  '2. The serial format is SD-XXXX (e.g. SD-0124).\n'
                  '3. Ensure the ESP32 controller is powered on and connected to a 2.4 GHz Wi-Fi network.',
                  style: TextStyle(
                      fontSize: 13, color: secondaryText, height: 1.5),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final isDark = theme.brightness == Brightness.dark;
    final bg = theme.scaffoldBackgroundColor;
    final cardBg = theme.cardTheme.color ?? theme.colorScheme.surface;
    final primaryText = theme.colorScheme.onSurface;
    final secondaryText = primaryText.withValues(alpha: 0.6);

    final isOnline = HardwareService.isDeviceOnline(_deviceData);
    final battery = (_deviceData?['batteryPercent'] as num?)?.toInt();
    final modelName = _deviceData?['model'] as String? ?? 'SmartDose Dispenser';
    final firmware = _deviceData?['firmwareVersion'] as String? ?? 'Unknown';
    final ssid = _deviceData?['wifiSSID'] as String? ?? 'Unknown';
    final rssi = (_deviceData?['wifiRSSI'] as num?)?.toInt();
    final lastSync = _deviceData?['lastSyncAt'] as Timestamp?;
    final syncStr = lastSync != null
        ? DateFormat('MMM d, hh:mm a').format(lastSync.toDate())
        : 'No sync received';
    final ip = _deviceData?['ipAddress'] as String? ?? 'Unknown';
    final compartments = (_deviceData?['compartmentCount'] as num?)?.toInt();
    final uptimeSec = (_deviceData?['uptimeSec'] as num?)?.toInt();
    final uptime = uptimeSec == null ? null : uptimeSec ~/ 3600;
    final syncedUtc =
        (_deviceData?['offlineScheduleSyncedUtc'] as num?)?.toInt();
    final cacheAge = syncedUtc != null &&
            syncedUtc >= 1700000000 &&
            syncedUtc <= 4294967295
        ? DateTime.now().difference(
            DateTime.fromMillisecondsSinceEpoch(syncedUtc * 1000, isUtc: true))
        : null;
    final offlineCacheFresh = _deviceData?['offlineScheduleReady'] == true &&
        cacheAge != null &&
        cacheAge >= const Duration(seconds: -30) &&
        cacheAge <= const Duration(hours: 24);

    String wifiStrength = 'Unknown';
    IconData wifiIcon = Icons.wifi_off_rounded;
    Color wifiColor = Colors.grey;
    if (rssi != null) {
      if (rssi >= -50) {
        wifiStrength = 'Excellent';
        wifiIcon = Icons.wifi_rounded;
        wifiColor = const Color(0xFF00A36C);
      } else if (rssi >= -65) {
        wifiStrength = 'Good';
        wifiIcon = Icons.wifi_rounded;
        wifiColor = const Color(0xFF10B981);
      } else {
        wifiStrength = 'Fair';
        wifiIcon = Icons.wifi_2_bar_rounded;
        wifiColor = const Color(0xFFF59E0B);
      }
    }

    return Scaffold(
      backgroundColor: bg,
      appBar: AppBar(
        backgroundColor: bg,
        elevation: 0,
        leading: IconButton(
          icon: Icon(Icons.arrow_back_ios_new_rounded,
              color: primaryText, size: 20),
          onPressed: () => Navigator.pop(context),
        ),
        title: Text(
          'Device Status',
          style: TextStyle(
            fontSize: 20,
            fontWeight: FontWeight.bold,
            color: primaryText,
          ),
        ),
        actions: [
          if (_deviceId != null && _deviceId!.isNotEmpty)
            IconButton(
              icon: const Icon(LucideIcons.qrCode, color: Color(0xFF00A36C)),
              tooltip: 'View Device QR',
              onPressed: _showDeviceQrModal,
            ),
          IconButton(
            icon: const Icon(Icons.refresh_rounded, color: Color(0xFF00A36C)),
            onPressed: _refresh,
          ),
          const SizedBox(width: 8),
        ],
      ),
      body: _loading
          ? const Center(
              child: CircularProgressIndicator(color: Color(0xFF00A36C)))
          : _loadErrorTitle != null
              ? _buildDeviceLoadError(context)
              : (_deviceId == null || _deviceId!.trim().isEmpty)
                  ? _buildUnpairedState(context)
                  : RefreshIndicator(
                      onRefresh: _refresh,
                      color: const Color(0xFF00A36C),
                      child: SingleChildScrollView(
                        physics: const AlwaysScrollableScrollPhysics(),
                        padding: const EdgeInsets.symmetric(
                            horizontal: 20, vertical: 16),
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            // ── Status Banner Card ─────────────────────────────
                            Container(
                              width: double.infinity,
                              padding: const EdgeInsets.all(22),
                              decoration: BoxDecoration(
                                gradient: LinearGradient(
                                  begin: Alignment.topLeft,
                                  end: Alignment.bottomRight,
                                  colors: isOnline
                                      ? [
                                          const Color(0xFF00A36C),
                                          const Color(0xFF00C882)
                                        ]
                                      : [
                                          const Color(0xFF475569),
                                          const Color(0xFF64748B)
                                        ],
                                ),
                                borderRadius: BorderRadius.circular(28),
                                boxShadow: [
                                  BoxShadow(
                                    color: (isOnline
                                            ? const Color(0xFF00A36C)
                                            : const Color(0xFF475569))
                                        .withValues(alpha: 0.3),
                                    blurRadius: 16,
                                    offset: const Offset(0, 6),
                                  ),
                                ],
                              ),
                              child: Column(
                                crossAxisAlignment: CrossAxisAlignment.start,
                                children: [
                                  Row(
                                    children: [
                                      Container(
                                        width: 50,
                                        height: 50,
                                        decoration: BoxDecoration(
                                          color: Colors.white
                                              .withValues(alpha: 0.2),
                                          shape: BoxShape.circle,
                                        ),
                                        child: const Icon(LucideIcons.cpu,
                                            color: Colors.white, size: 26),
                                      ),
                                      const SizedBox(width: 14),
                                      Expanded(
                                        child: Column(
                                          crossAxisAlignment:
                                              CrossAxisAlignment.start,
                                          children: [
                                            Text(modelName,
                                                style: const TextStyle(
                                                    color: Colors.white,
                                                    fontSize: 18,
                                                    fontWeight:
                                                        FontWeight.bold)),
                                            const SizedBox(height: 2),
                                            Text(
                                              _deviceId != null
                                                  ? 'ID: ${_deviceId!.substring(0, _deviceId!.length > 8 ? 8 : _deviceId!.length).toUpperCase()}'
                                                  : 'Raspberry Pi Hub',
                                              style: const TextStyle(
                                                  color: Colors.white70,
                                                  fontSize: 13),
                                            ),
                                          ],
                                        ),
                                      ),
                                      // Online/Offline Pill Badge
                                      Container(
                                        padding: const EdgeInsets.symmetric(
                                            horizontal: 12, vertical: 6),
                                        decoration: BoxDecoration(
                                          color: Colors.white
                                              .withValues(alpha: 0.2),
                                          borderRadius:
                                              BorderRadius.circular(20),
                                        ),
                                        child: Row(
                                          mainAxisSize: MainAxisSize.min,
                                          children: [
                                            Container(
                                              width: 8,
                                              height: 8,
                                              decoration: BoxDecoration(
                                                color: isOnline
                                                    ? Colors.greenAccent
                                                    : Colors.white54,
                                                shape: BoxShape.circle,
                                              ),
                                            ),
                                            const SizedBox(width: 6),
                                            Text(
                                              isOnline ? 'Online' : 'Offline',
                                              style: const TextStyle(
                                                  color: Colors.white,
                                                  fontSize: 13,
                                                  fontWeight: FontWeight.bold),
                                            ),
                                          ],
                                        ),
                                      ),
                                    ],
                                  ),
                                  const SizedBox(height: 20),
                                  // Stats row
                                  Row(
                                    children: [
                                      _statItem(
                                          Icons.battery_full_rounded,
                                          battery == null ? '--' : '$battery%',
                                          'Battery',
                                          Colors.white),
                                      _vDivider(),
                                      _statItem(wifiIcon, wifiStrength,
                                          'Signal', Colors.white),
                                      _vDivider(),
                                      _statItem(
                                          LucideIcons.box,
                                          compartments?.toString() ?? '--',
                                          'Slots',
                                          Colors.white),
                                      _vDivider(),
                                      _statItem(
                                          Icons.access_time_rounded,
                                          uptime == null ? '--' : '${uptime}h',
                                          'Uptime',
                                          Colors.white),
                                    ],
                                  ),
                                ],
                              ),
                            ),

                            const SizedBox(height: 24),

                            // ── Hardware & System Info ─────────────────────────────
                            Text('Hardware & System',
                                style: TextStyle(
                                    fontSize: 18,
                                    fontWeight: FontWeight.bold,
                                    color: primaryText)),
                            const SizedBox(height: 12),
                            _cardWrapper(cardBg, isDark, [
                              _rowTile(
                                icon: LucideIcons.cpu,
                                label: 'Main Controller',
                                value: 'ESP32 Dual-Core',
                                primaryText: primaryText,
                                secondaryText: secondaryText,
                                showDivider: true,
                              ),
                              _rowTile(
                                icon: LucideIcons.box,
                                label: 'System Host',
                                value: 'ESP32 Wi-Fi',
                                primaryText: primaryText,
                                secondaryText: secondaryText,
                                showDivider: true,
                              ),
                              _rowTile(
                                icon: Icons.system_update_rounded,
                                label: 'Firmware Version',
                                value: firmware,
                                primaryText: primaryText,
                                secondaryText: secondaryText,
                                showDivider: true,
                              ),
                              _rowTile(
                                icon: Icons.schedule,
                                label: 'Offline schedules',
                                value: offlineCacheFresh
                                    ? '${_deviceData?['offlineScheduleCount'] ?? 0} cached; up to 24h from sync'
                                    : 'Not ready; update firmware and sync',
                                primaryText: primaryText,
                                secondaryText: secondaryText,
                                showDivider: true,
                              ),
                              _rowTile(
                                icon: Icons.pause_circle_outline,
                                label: 'Automatic dosing',
                                value: _deviceData?['autoDispensePaused'] ==
                                        true
                                    ? 'Paused; inspect the last dose and dispenser'
                                    : 'No safety hold reported',
                                primaryText: primaryText,
                                secondaryText: secondaryText,
                                showDivider: true,
                              ),
                              _rowTile(
                                icon: Icons.sms_outlined,
                                label: 'Cellular SMS',
                                value: switch (
                                    _deviceData?['offlineSmsOutcome']) {
                                  'sent' => 'Accepted by modem',
                                  'failed' => 'Failed',
                                  'unknown' =>
                                    'Outcome unknown; do not resend blindly',
                                  'pending' => 'Pending',
                                  _ => 'No offline SMS outcome reported',
                                },
                                primaryText: primaryText,
                                secondaryText: secondaryText,
                                showDivider: true,
                              ),
                              _rowTile(
                                icon: Icons.contact_phone_outlined,
                                label: 'Offline SMS contacts',
                                value: _deviceData?['smsContactsReady'] == true
                                    ? '${_deviceData?['smsContactCount'] ?? 0} cached; valid up to 24h from sync'
                                    : _deviceData?['smsAlertsEnabled'] == false
                                        ? 'SMS disabled or contacts not synced'
                                        : 'Sync emergency contacts while online',
                                primaryText: primaryText,
                                secondaryText: secondaryText,
                                showDivider: false,
                              ),
                            ]),

                            const SizedBox(height: 24),

                            // ── Network Details ───────────────────────────────────
                            Text('Network Details',
                                style: TextStyle(
                                    fontSize: 18,
                                    fontWeight: FontWeight.bold,
                                    color: primaryText)),
                            const SizedBox(height: 12),
                            _cardWrapper(cardBg, isDark, [
                              _rowTile(
                                icon: Icons.wifi_rounded,
                                label: 'Wi-Fi Network',
                                value: ssid,
                                primaryText: primaryText,
                                secondaryText: secondaryText,
                                showDivider: true,
                              ),
                              _rowTile(
                                icon: wifiIcon,
                                label: 'Signal Quality',
                                value: rssi == null
                                    ? 'Unknown'
                                    : '$wifiStrength ($rssi dBm)',
                                primaryText: primaryText,
                                secondaryText: secondaryText,
                                valueColor: wifiColor,
                                showDivider: true,
                              ),
                              _rowTile(
                                icon: Icons.lan_outlined,
                                label: 'IP Address',
                                value: ip,
                                primaryText: primaryText,
                                secondaryText: secondaryText,
                                showDivider: true,
                              ),
                              _rowTile(
                                icon: Icons.sync_rounded,
                                label: 'Last Synced',
                                value: syncStr,
                                primaryText: primaryText,
                                secondaryText: secondaryText,
                                showDivider: false,
                              ),
                            ]),

                            const SizedBox(height: 24),

                            // ── Quick Controls ───────────────────────────────────
                            Text('Device Controls',
                                style: TextStyle(
                                    fontSize: 18,
                                    fontWeight: FontWeight.bold,
                                    color: primaryText)),
                            const SizedBox(height: 12),
                            _cardWrapper(cardBg, isDark, [
                              _actionTile(
                                icon: Icons.sync_rounded,
                                title: 'Force Sync Data',
                                subtitle:
                                    'Request immediate status sync from dispenser',
                                primaryText: primaryText,
                                secondaryText: secondaryText,
                                showDivider: true,
                                onTap: _sendingControl
                                    ? null
                                    : () => _sendDeviceCommand('sync'),
                              ),
                              _actionTile(
                                icon: Icons.restart_alt_rounded,
                                title: 'Restart System',
                                subtitle:
                                    'Soft restart ESP32 dispenser controller',
                                primaryText: primaryText,
                                secondaryText: secondaryText,
                                showDivider: true,
                                onTap: _sendingControl
                                    ? null
                                    : () => _sendDeviceCommand('restart'),
                              ),
                              _actionTile(
                                icon: Icons.link_off_rounded,
                                title: 'Unpair Device',
                                subtitle: 'Disconnect this SmartDose unit',
                                primaryText: primaryText,
                                secondaryText: secondaryText,
                                showDivider: false,
                                isDestructive: true,
                                onTap: () => _confirmUnpair(),
                              ),
                            ]),

                            const SizedBox(height: 30),
                          ],
                        ),
                      ),
                    ),
    );
  }

  Widget _statItem(IconData icon, String value, String label, Color color) {
    return Expanded(
      child: Column(
        children: [
          Icon(icon, color: color, size: 18),
          const SizedBox(height: 4),
          Text(value,
              style: const TextStyle(
                  color: Colors.white,
                  fontSize: 14,
                  fontWeight: FontWeight.bold)),
          Text(label,
              style: const TextStyle(color: Colors.white70, fontSize: 11)),
        ],
      ),
    );
  }

  Widget _vDivider() {
    return Container(
        width: 1, height: 32, color: Colors.white.withValues(alpha: 0.2));
  }

  Widget _cardWrapper(Color cardBg, bool isDark, List<Widget> children) {
    return Container(
      decoration: BoxDecoration(
        color: cardBg,
        borderRadius: BorderRadius.circular(24),
        boxShadow: [
          BoxShadow(
            color: Colors.black.withValues(alpha: isDark ? 0.18 : 0.03),
            blurRadius: 12,
            offset: const Offset(0, 4),
          ),
        ],
      ),
      child: Column(children: children),
    );
  }

  Widget _rowTile({
    required IconData icon,
    required String label,
    required String value,
    required Color primaryText,
    required Color secondaryText,
    required bool showDivider,
    Color? valueColor,
  }) {
    final isDark = Theme.of(context).brightness == Brightness.dark;
    return Column(
      children: [
        Padding(
          padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 14),
          child: Row(
            crossAxisAlignment: CrossAxisAlignment.center,
            children: [
              Container(
                width: 40,
                height: 40,
                decoration: BoxDecoration(
                  color: isDark
                      ? const Color(0xFF1E2D25)
                      : const Color(0xFFE8F8F0),
                  shape: BoxShape.circle,
                ),
                child: Icon(icon, color: const Color(0xFF00A36C), size: 20),
              ),
              const SizedBox(width: 14),
              Expanded(
                flex: 4,
                child: Text(
                  label,
                  style: TextStyle(fontSize: 14, color: secondaryText),
                ),
              ),
              const SizedBox(width: 8),
              Expanded(
                flex: 5,
                child: Text(
                  value,
                  textAlign: TextAlign.right,
                  style: TextStyle(
                    fontSize: 14,
                    fontWeight: FontWeight.w600,
                    color: valueColor ?? primaryText,
                  ),
                ),
              ),
            ],
          ),
        ),
        if (showDivider)
          Divider(
              height: 1,
              indent: 72,
              endIndent: 18,
              color: Theme.of(context).dividerColor),
      ],
    );
  }

  Widget _actionTile({
    required IconData icon,
    required String title,
    required String subtitle,
    required Color primaryText,
    required Color secondaryText,
    required bool showDivider,
    bool isDestructive = false,
    required VoidCallback? onTap,
  }) {
    final isDark = Theme.of(context).brightness == Brightness.dark;
    final iconColor =
        isDestructive ? const Color(0xFFEF4444) : const Color(0xFF00A36C);
    final iconBg = isDestructive
        ? (isDark ? const Color(0xFF3B1212) : const Color(0xFFFEE2E2))
        : (isDark ? const Color(0xFF1E2D25) : const Color(0xFFE8F8F0));

    return Column(
      children: [
        InkWell(
          onTap: onTap,
          borderRadius: BorderRadius.circular(16),
          child: Padding(
            padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 14),
            child: Row(
              children: [
                Container(
                  width: 40,
                  height: 40,
                  decoration:
                      BoxDecoration(color: iconBg, shape: BoxShape.circle),
                  child: Icon(icon, color: iconColor, size: 20),
                ),
                const SizedBox(width: 14),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(title,
                          style: TextStyle(
                              fontSize: 15,
                              fontWeight: FontWeight.bold,
                              color: isDestructive
                                  ? const Color(0xFFEF4444)
                                  : primaryText)),
                      const SizedBox(height: 2),
                      Text(subtitle,
                          style: TextStyle(fontSize: 12, color: secondaryText)),
                    ],
                  ),
                ),
                Icon(Icons.chevron_right_rounded,
                    color: secondaryText, size: 22),
              ],
            ),
          ),
        ),
        if (showDivider)
          Divider(
              height: 1,
              indent: 72,
              endIndent: 18,
              color: Theme.of(context).dividerColor),
      ],
    );
  }

  void _confirmUnpair() {
    final cardBg = Theme.of(context).cardTheme.color ??
        Theme.of(context).colorScheme.surface;
    showDialog(
      context: context,
      builder: (ctx) => AlertDialog(
        backgroundColor: cardBg,
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(28)),
        contentPadding: const EdgeInsets.all(24),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            Container(
              width: 60,
              height: 60,
              decoration: const BoxDecoration(
                  color: Color(0xFFFEE2E2), shape: BoxShape.circle),
              child: const Icon(Icons.link_off_rounded,
                  color: Color(0xFFEF4444), size: 28),
            ),
            const SizedBox(height: 16),
            const Text('Unpair Device?',
                textAlign: TextAlign.center,
                style: TextStyle(fontSize: 20, fontWeight: FontWeight.bold)),
            const SizedBox(height: 8),
            Text(
              'This will disconnect SmartDose from your account. You can re-pair it at any time.',
              textAlign: TextAlign.center,
              style: TextStyle(
                  fontSize: 14,
                  color: Theme.of(context)
                      .colorScheme
                      .onSurface
                      .withValues(alpha: 0.65),
                  height: 1.4),
            ),
            const SizedBox(height: 22),
            Row(
              children: [
                Expanded(
                  child: OutlinedButton(
                    style: OutlinedButton.styleFrom(
                      padding: const EdgeInsets.symmetric(vertical: 14),
                      shape: RoundedRectangleBorder(
                          borderRadius: BorderRadius.circular(16)),
                    ),
                    onPressed: () => Navigator.pop(ctx),
                    child: const Text('Cancel'),
                  ),
                ),
                const SizedBox(width: 12),
                Expanded(
                  child: ElevatedButton(
                    style: ElevatedButton.styleFrom(
                      backgroundColor: const Color(0xFFEF4444),
                      padding: const EdgeInsets.symmetric(vertical: 14),
                      elevation: 0,
                      shape: RoundedRectangleBorder(
                          borderRadius: BorderRadius.circular(16)),
                    ),
                    onPressed: () async {
                      Navigator.pop(ctx);
                      final uid = _targetUid;
                      if (uid == null) return;
                      await _pairingService.unpairDevice(
                        deviceId: _deviceId ?? '',
                        patientUid: uid,
                      );
                      if (mounted) Navigator.pop(context);
                    },
                    child: const Text('Unpair',
                        style: TextStyle(color: Colors.white)),
                  ),
                ),
              ],
            ),
          ],
        ),
      ),
    );
  }
}
