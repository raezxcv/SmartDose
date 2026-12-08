import 'dart:async';
import 'package:flutter/material.dart';
import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:firebase_auth/firebase_auth.dart';
import 'package:intl/intl.dart';
import 'package:lucide_icons_flutter/lucide_icons.dart';
import 'alerts_tab.dart';
import 'package:smartdose/shared/widgets/smartdose_loading.dart';
import 'package:smartdose/services/compartment_paths.dart';
import 'package:smartdose/services/dose_outcome.dart';
import 'package:smartdose/services/hardware_service.dart';
import '../widgets/standby_control.dart';

class PatientMedsTab extends StatefulWidget {
  final bool isCaregiver;
  final String? patientUid;
  final String initialSection;
  final bool isStandalone;
  final FirebaseFirestore? firestore;
  final String? Function()? currentUserUid;
  final Duration loadTimeout;
  final HardwareService? hardwareService;
  final DateTime Function()? now;

  const PatientMedsTab({
    super.key,
    this.isCaregiver = false,
    this.patientUid,
    this.initialSection = 'schedule',
    this.isStandalone = false,
    this.firestore,
    this.currentUserUid,
    this.loadTimeout = const Duration(seconds: 12),
    this.hardwareService,
    this.now,
  });

  @override
  State<PatientMedsTab> createState() => _PatientMedsTabState();
}

class _PatientMedsTabState extends State<PatientMedsTab> {
  int _selectedDateIndex = 0;
  late List<DateTime> _weekDays;
  late String _selectedSection;

  // Linked device ID — fetched from users/{uid}.deviceId on init
  String? _linkedDeviceId;
  bool _resolvingDevice = true;
  int _scopeGeneration = 0;

  Stream<QuerySnapshot<Map<String, dynamic>>>? _schedulesStream;
  Stream<QuerySnapshot<Map<String, dynamic>>>? _compartmentsStream;
  Stream<DocumentSnapshot<Map<String, dynamic>>>? _deviceStatusStream;
  Timer? _deviceStatusTimer;
  bool _resumingSchedules = false;
  String? _resumedDeviceId;
  DateTime? _resumedAt;
  int? _resumedFromHeartbeatMs;
  int? _latestDeviceHeartbeatMs;
  StreamSubscription? _compartmentSub;
  StreamSubscription<QuerySnapshot<Map<String, dynamic>>>? _logsSub;
  bool _isInventoryLoaded = false;
  Object? _inventoryLoadError;
  List<QueryDocumentSnapshot<Map<String, dynamic>>> _latestCompartmentDocs = [];
  List<QueryDocumentSnapshot<Map<String, dynamic>>> _latestLogDocs = [];

  FirebaseFirestore get _db => widget.firestore ?? FirebaseFirestore.instance;
  DateTime get _now => widget.now != null ? widget.now!() : DateTime.now();
  String? get _uid {
    final patient = widget.patientUid?.trim();
    if (patient != null && patient.isNotEmpty) return patient;
    if (widget.isCaregiver) return null;
    return widget.currentUserUid != null
        ? widget.currentUserUid!()
        : FirebaseAuth.instance.currentUser?.uid;
  }

  @override
  void initState() {
    super.initState();
    _selectedSection = widget.initialSection;
    _generateWeekDays();
    _initStreams();
    _deviceStatusTimer = Timer.periodic(const Duration(seconds: 15), (_) {
      if (mounted && _selectedSection == 'schedule') setState(() {});
    });
  }

  @override
  void dispose() {
    _scopeGeneration++;
    _compartmentSub?.cancel();
    _logsSub?.cancel();
    _deviceStatusTimer?.cancel();
    super.dispose();
  }

  @override
  void didUpdateWidget(PatientMedsTab oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.patientUid != widget.patientUid) {
      _initStreams();
    }
    if (oldWidget.initialSection != widget.initialSection) {
      setState(() => _selectedSection = widget.initialSection);
    }
  }

  // ── Resolve which deviceId this patient is connected to, then start streams
  void _initStreams() {
    final generation = ++_scopeGeneration;
    final uid = _uid;
    _linkedDeviceId = null;
    _resumedDeviceId = null;
    _resumedAt = null;
    _resumedFromHeartbeatMs = null;
    _latestDeviceHeartbeatMs = null;
    _latestCompartmentDocs = [];
    _latestLogDocs = [];
    _isInventoryLoaded = false;
    _inventoryLoadError = null;
    _resolvingDevice = uid != null && uid.isNotEmpty;
    _compartmentsStream = null;
    _schedulesStream = null;
    _deviceStatusStream = null;
    _compartmentSub?.cancel();
    _logsSub?.cancel();
    if (uid == null || uid.isEmpty) {
      _schedulesStream = null;
      return;
    }

    _db
        .collection('users')
        .doc(uid)
        .get(const GetOptions(source: Source.server))
        .timeout(widget.loadTimeout)
        .then((userDoc) {
      if (!mounted || generation != _scopeGeneration || _uid != uid) return;
      final deviceId = (userDoc.data()?['deviceId'] as String? ?? '').trim();
      setState(() {
        _linkedDeviceId = deviceId.isNotEmpty ? deviceId : null;
        _resolvingDevice = false;
        if (deviceId.isNotEmpty) {
          _deviceStatusStream =
              _db.collection('devices').doc(deviceId).snapshots();
          _schedulesStream = _withInitialDeadline(_db
              .collection('schedules')
              .where('patientUid', isEqualTo: uid)
              .where('deviceId', isEqualTo: deviceId)
              .snapshots());
          _subscribeToCompartments(uid, deviceId, generation);
          _subscribeToLogs(uid, deviceId, generation);
        }
      });
    }).catchError((Object error) {
      if (!mounted || generation != _scopeGeneration || _uid != uid) return;
      setState(() {
        _resolvingDevice = false;
        _inventoryLoadError = error;
        _schedulesStream =
            Stream<QuerySnapshot<Map<String, dynamic>>>.multi((sink) {
          sink.addError(error);
          sink.close();
        });
      });
    });
  }

  // A live stream can remain silent while offline. Bound only its first result;
  // healthy subscriptions may legitimately have no further changes for hours.
  Stream<QuerySnapshot<Map<String, dynamic>>> _withInitialDeadline(
      Stream<QuerySnapshot<Map<String, dynamic>>> source) {
    return Stream<QuerySnapshot<Map<String, dynamic>>>.multi((sink) {
      var receivedResult = false;
      final timer = Timer(widget.loadTimeout, () {
        if (!receivedResult) {
          sink.addError(TimeoutException('The initial data load timed out.'));
        }
      });
      final subscription = source.listen((snapshot) {
        receivedResult = true;
        timer.cancel();
        sink.add(snapshot);
      }, onError: (Object error, StackTrace stack) {
        receivedResult = true;
        timer.cancel();
        sink.addError(error, stack);
      }, onDone: () {
        timer.cancel();
        if (!receivedResult) {
          sink.addError(
              StateError('The data connection closed before loading.'));
        }
        sink.close();
      });
      sink.onCancel = () {
        timer.cancel();
        unawaited(subscription.cancel());
      };
    });
  }

  void _subscribeToCompartments(String uid, String deviceId, int generation) {
    if (_uid != uid || generation != _scopeGeneration) return;
    _compartmentSub?.cancel();
    _compartmentsStream = _withInitialDeadline(_db
        .collection('compartments')
        .where('deviceId', isEqualTo: deviceId)
        .where('patientUid', isEqualTo: uid)
        .snapshots());
    _compartmentSub = _compartmentsStream!.listen((snap) {
      if (mounted && _uid == uid && generation == _scopeGeneration) {
        setState(() {
          _latestCompartmentDocs = _currentDeviceCompartments(snap.docs);
          _isInventoryLoaded = true;
          _inventoryLoadError = null;
        });
      }
    }, onError: (Object error) {
      if (mounted && _uid == uid && generation == _scopeGeneration) {
        setState(() {
          _latestCompartmentDocs = [];
          _isInventoryLoaded = false;
          _inventoryLoadError = error;
        });
      }
    });
  }

  void _subscribeToLogs(String uid, String deviceId, int generation) {
    if (_uid != uid || generation != _scopeGeneration) return;
    _logsSub?.cancel();
    _logsSub = _db
        .collection('dispensingLogs')
        .where('patientUid', isEqualTo: uid)
        .where('deviceId', isEqualTo: deviceId)
        .snapshots()
        .listen((snap) {
      if (mounted && _uid == uid && generation == _scopeGeneration) {
        setState(() {
          _latestLogDocs = snap.docs;
        });
      }
    }, onError: (_) {});
  }

  int? _compartmentNumber(QueryDocumentSnapshot<Map<String, dynamic>> doc) {
    final raw = doc.data()['compartmentNumber'];
    final number = raw is num ? raw.toInt() : int.tryParse('$raw');
    final suffix = RegExp(r'(?:^comp_|_comp_)([0-9]+)$').firstMatch(doc.id);
    final slot = number ?? int.tryParse(suffix?.group(1) ?? '');
    return slot != null && slot >= 1 && slot <= 10 ? slot : null;
  }

  int? _scheduleCompartmentNumber(Map<String, dynamic> schedule) {
    final primary = schedule['compCode'];
    final fallback = schedule['compartment'];
    final value = primary is String && primary.isNotEmpty ? primary : fallback;
    if (value is! String) return null;
    final match = RegExp(r'^(?:C|Compartment )?([0-9]+)$').firstMatch(value);
    final slot = int.tryParse(match?.group(1) ?? '');
    return slot != null && slot >= 1 && slot <= 10 ? slot : null;
  }

  List<QueryDocumentSnapshot<Map<String, dynamic>>> _currentDeviceCompartments(
      Iterable<QueryDocumentSnapshot<Map<String, dynamic>>> documents) {
    final uid = _uid;
    final deviceId = _linkedDeviceId;
    if (uid == null || deviceId == null) return [];
    final bySlot = <int, QueryDocumentSnapshot<Map<String, dynamic>>>{};
    for (final doc in documents) {
      final data = doc.data();
      if (data['patientUid'] != uid || data['deviceId'] != deviceId) continue;
      final slot = _compartmentNumber(doc);
      if (slot == null) continue;
      final previous = bySlot[slot];
      if (previous == null || doc.id == compartmentDocumentId(deviceId, slot)) {
        bySlot[slot] = doc;
      }
    }
    final slots = bySlot.keys.toList()..sort();
    return slots.map((slot) => bySlot[slot]!).toList();
  }

  Widget _buildDataError(String title, Object? error) {
    final message = error is FirebaseException &&
            error.code == 'permission-denied'
        ? 'Check that your patient has approved your connection and linked this dispenser.'
        : 'Check your internet connection, then try again.';
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 32),
      child: Column(children: [
        const Icon(Icons.cloud_off_outlined, size: 40, color: Colors.grey),
        const SizedBox(height: 12),
        Text(title,
            textAlign: TextAlign.center,
            style: const TextStyle(fontWeight: FontWeight.bold)),
        const SizedBox(height: 8),
        Text(message, textAlign: TextAlign.center),
        const SizedBox(height: 12),
        FilledButton(
            onPressed: () => setState(_initStreams),
            child: const Text('Retry')),
      ]),
    );
  }

  Widget _buildDataLoading() => const Padding(
        padding: EdgeInsets.symmetric(vertical: 60),
        child: Center(child: SmartDoseLoading(size: 80)),
      );

  Widget _buildConnectionNotice() => Padding(
        padding: const EdgeInsets.symmetric(vertical: 32),
        child: Text(
          _uid == null
              ? 'Connect to a patient first to manage their medication schedule and pill inventory.'
              : 'Connect your patient\'s dispenser first to view its medication schedule and pill inventory.',
          textAlign: TextAlign.center,
        ),
      );

  Future<void> _resumeSchedules() async {
    final deviceId = _linkedDeviceId;
    final uid = _uid;
    if (deviceId == null || uid == null || _resumingSchedules) return;
    var inspected = false;
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (dialogContext) => StatefulBuilder(
        builder: (dialogContext, setDialogState) {
          final theme = Theme.of(dialogContext);
          final isDark = theme.brightness == Brightness.dark;
          final primaryTextColor = theme.colorScheme.onSurface;
          final secondaryTextColor = primaryTextColor.withValues(alpha: 0.72);
          const emerald = Color(0xFF00A36C);

          return AlertDialog(
            backgroundColor: isDark ? const Color(0xFF1A1F24) : Colors.white,
            insetPadding:
                const EdgeInsets.symmetric(horizontal: 20, vertical: 24),
            shape:
                RoundedRectangleBorder(borderRadius: BorderRadius.circular(24)),
            titlePadding: const EdgeInsets.fromLTRB(22, 22, 22, 10),
            contentPadding: const EdgeInsets.fromLTRB(22, 4, 22, 8),
            actionsPadding: const EdgeInsets.fromLTRB(22, 8, 22, 20),
            title: Row(
              children: [
                Container(
                  width: 40,
                  height: 40,
                  decoration: BoxDecoration(
                    color: emerald.withValues(alpha: 0.14),
                    shape: BoxShape.circle,
                  ),
                  child: const Icon(Icons.health_and_safety_outlined,
                      color: emerald, size: 22),
                ),
                const SizedBox(width: 12),
                Expanded(
                  child: Text(
                    'Resume automatic dispensing?',
                    style: TextStyle(
                      fontSize: 18,
                      fontWeight: FontWeight.w800,
                      color: primaryTextColor,
                      height: 1.25,
                    ),
                  ),
                ),
              ],
            ),
            content: SingleChildScrollView(
              child: Column(
                mainAxisSize: MainAxisSize.min,
                crossAxisAlignment: CrossAxisAlignment.stretch,
                children: [
                  Container(
                    padding: const EdgeInsets.all(14),
                    decoration: BoxDecoration(
                      color: isDark
                          ? const Color(0xFF12161A)
                          : const Color(0xFFF8FAFC),
                      borderRadius: BorderRadius.circular(16),
                      border: Border.all(
                        color: theme.dividerColor.withValues(alpha: 0.7),
                      ),
                    ),
                    child: Text(
                      'A scheduled dose due now may dispense immediately after resuming. A dose up to 4 minutes late may still dispense; older missed doses are not replayed. Check dosing instructions before continuing.',
                      style: TextStyle(
                        fontSize: 13.5,
                        height: 1.45,
                        color: secondaryTextColor,
                      ),
                    ),
                  ),
                  const SizedBox(height: 14),
                  Material(
                    color: inspected
                        ? emerald.withValues(alpha: isDark ? 0.14 : 0.08)
                        : (isDark
                            ? const Color(0xFF12161A)
                            : const Color(0xFFF8FAFC)),
                    clipBehavior: Clip.antiAlias,
                    shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(16),
                      side: BorderSide(
                        color: inspected
                            ? emerald.withValues(alpha: 0.6)
                            : theme.dividerColor,
                      ),
                    ),
                    child: CheckboxListTile(
                      value: inspected,
                      onChanged: (value) =>
                          setDialogState(() => inspected = value == true),
                      activeColor: emerald,
                      checkColor: Colors.white,
                      contentPadding: const EdgeInsets.symmetric(
                          horizontal: 10, vertical: 4),
                      title: Text(
                        'I checked the tray, dispenser and previous dose outcome.',
                        style: TextStyle(
                          fontSize: 13.5,
                          fontWeight: FontWeight.w600,
                          color: primaryTextColor,
                          height: 1.35,
                        ),
                      ),
                      controlAffinity: ListTileControlAffinity.leading,
                    ),
                  ),
                ],
              ),
            ),
            actions: [
              Row(
                children: [
                  Expanded(
                    child: OutlinedButton(
                      onPressed: () => Navigator.pop(dialogContext, false),
                      style: OutlinedButton.styleFrom(
                        foregroundColor: primaryTextColor,
                        side: BorderSide(
                          color: theme.dividerColor.withValues(alpha: 0.9),
                        ),
                        padding: const EdgeInsets.symmetric(vertical: 13),
                        shape: RoundedRectangleBorder(
                          borderRadius: BorderRadius.circular(14),
                        ),
                      ),
                      child: const Text(
                        'Cancel',
                        style: TextStyle(fontWeight: FontWeight.w600),
                      ),
                    ),
                  ),
                  const SizedBox(width: 10),
                  Expanded(
                    child: FilledButton(
                      onPressed: inspected
                          ? () => Navigator.pop(dialogContext, true)
                          : null,
                      style: FilledButton.styleFrom(
                        backgroundColor: emerald,
                        foregroundColor: Colors.white,
                        disabledBackgroundColor: isDark
                            ? const Color(0xFF272D34)
                            : const Color(0xFFE2E8F0),
                        disabledForegroundColor:
                            isDark ? Colors.white38 : Colors.black38,
                        padding: const EdgeInsets.symmetric(vertical: 13),
                        shape: RoundedRectangleBorder(
                          borderRadius: BorderRadius.circular(14),
                        ),
                      ),
                      child: const Text(
                        'Confirm resume',
                        style: TextStyle(fontWeight: FontWeight.bold),
                      ),
                    ),
                  ),
                ],
              ),
            ],
          );
        },
      ),
    );
    if (confirmed != true ||
        !mounted ||
        _uid != uid ||
        _linkedDeviceId != deviceId) {
      return;
    }
    final priorHeartbeatMs = _latestDeviceHeartbeatMs;
    setState(() => _resumingSchedules = true);
    try {
      await (widget.hardwareService ?? HardwareService.instance).sendCommand(
          deviceId: deviceId,
          expectedPatientUid: uid,
          type: 'resume_schedules');
      var serverCleared = false;
      var refreshedHeartbeatMs = priorHeartbeatMs;
      try {
        final refreshed = await _db
            .collection('devices')
            .doc(deviceId)
            .get(const GetOptions(source: Source.server))
            .timeout(const Duration(seconds: 4));
        final refreshedData = refreshed.data();
        serverCleared = refreshedData?['autoDispensePaused'] == false;
        final rawHeartbeat = refreshedData?['lastHeartbeat'];
        if (rawHeartbeat is Timestamp) {
          refreshedHeartbeatMs = rawHeartbeat.millisecondsSinceEpoch;
        }
      } catch (_) {}
      if (mounted && _uid == uid && _linkedDeviceId == deviceId) {
        setState(() {
          if (serverCleared) {
            _resumedDeviceId = null;
            _resumedAt = null;
            _resumedFromHeartbeatMs = null;
          } else {
            _resumedDeviceId = deviceId;
            _resumedAt = _now;
            _resumedFromHeartbeatMs = refreshedHeartbeatMs;
          }
        });
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          content: Text(serverCleared
              ? 'Resume acknowledged by the dispenser. Automatic dispensing is active.'
              : 'Resume acknowledged by the dispenser. Check its next status update.'),
          backgroundColor: const Color(0xFF00A36C),
        ));
      }
    } on HardwareCommandException catch (error) {
      if (mounted && _uid == uid && _linkedDeviceId == deviceId) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          content: Text(error.message),
          backgroundColor: const Color(0xFFEF4444),
        ));
      }
    } finally {
      if (mounted) setState(() => _resumingSchedules = false);
    }
  }

  Widget _buildSafetyNoticeCard({
    required IconData icon,
    required Color accentColor,
    required String title,
    required String detail,
    String? secondaryTitle,
    String? secondaryDetail,
    Widget? action,
  }) {
    final theme = Theme.of(context);
    final isDark = theme.brightness == Brightness.dark;
    final primaryTextColor = theme.colorScheme.onSurface;
    final secondaryTextColor = primaryTextColor.withValues(alpha: 0.78);
    final tintBg = Color.alphaBlend(
      accentColor.withValues(alpha: isDark ? 0.14 : 0.08),
      theme.cardTheme.color ?? theme.colorScheme.surface,
    );

    return Container(
      margin: const EdgeInsets.only(bottom: 12),
      padding: const EdgeInsets.all(16),
      decoration: BoxDecoration(
        color: tintBg,
        borderRadius: BorderRadius.circular(20),
        border: Border.all(
          color: accentColor.withValues(alpha: 0.45),
          width: 1.2,
        ),
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Container(
                width: 40,
                height: 40,
                decoration: BoxDecoration(
                  color: accentColor.withValues(alpha: 0.16),
                  shape: BoxShape.circle,
                ),
                child: Icon(icon, color: accentColor, size: 22),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      title,
                      style: TextStyle(
                        fontSize: 15,
                        fontWeight: FontWeight.w800,
                        color: primaryTextColor,
                      ),
                    ),
                    const SizedBox(height: 4),
                    Text(
                      detail,
                      style: TextStyle(
                        fontSize: 13,
                        height: 1.4,
                        color: secondaryTextColor,
                      ),
                    ),
                  ],
                ),
              ),
            ],
          ),
          if (secondaryTitle != null && secondaryDetail != null) ...[
            const SizedBox(height: 12),
            Container(
              width: double.infinity,
              padding: const EdgeInsets.all(12),
              decoration: BoxDecoration(
                color: accentColor.withValues(alpha: 0.1),
                borderRadius: BorderRadius.circular(14),
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    secondaryTitle,
                    style: TextStyle(
                      fontSize: 13.5,
                      fontWeight: FontWeight.bold,
                      color: primaryTextColor,
                    ),
                  ),
                  const SizedBox(height: 2),
                  Text(
                    secondaryDetail,
                    style: TextStyle(
                      fontSize: 12.5,
                      height: 1.35,
                      color: secondaryTextColor,
                    ),
                  ),
                ],
              ),
            ),
          ],
          if (action != null) ...[
            const SizedBox(height: 14),
            action,
          ],
        ],
      ),
    );
  }

  Widget _buildScheduleSafetyNotice() {
    final stream = _deviceStatusStream;
    if (stream == null) return const SizedBox.shrink();
    return StreamBuilder<DocumentSnapshot<Map<String, dynamic>>>(
      stream: stream,
      builder: (context, snapshot) {
        final device = snapshot.data?.data();
        final verifiedOwner = device?['patientUid'] == _uid;
        final live = verifiedOwner && HardwareService.isDeviceOnline(device);
        final pauseReported = device?['autoDispensePaused'] is bool;
        final paused = device?['autoDispensePaused'] == true;
        final rawHeartbeat = device?['lastHeartbeat'];
        final heartbeatMs =
            rawHeartbeat is Timestamp ? rawHeartbeat.millisecondsSinceEpoch : null;
        _latestDeviceHeartbeatMs = heartbeatMs;

        final awaitingResumeHeartbeat = live &&
            paused &&
            _resumedDeviceId == _linkedDeviceId &&
            _resumedAt != null &&
            _now.difference(_resumedAt!) < const Duration(seconds: 75) &&
            heartbeatMs == _resumedFromHeartbeatMs;

        if (live && pauseReported &&
            StandbyView.supportsFirmware(device?['firmwareVersion'])) {
          final fresh = StandbyView.espReportFresh(device, DateTime.now());
          final known = device?['standbyEspStateKnown'] == true;
          final active = device?['standbyEspActive'];
          final desired = device?['standbyRequested'];
          final requestId = device?['standbyRequestId'];
          final espId = device?['standbyEspRequestId'];
          String? title;
          String? detail;
          if (!fresh || !known || active is! bool || desired is! bool ||
              requestId is! String || requestId.isEmpty || espId is! String) {
            title = 'Dispenser status unavailable';
            detail = 'The dispenser has not confirmed that it is ready. Check the dispenser and contact support before relying on scheduled dispensing.';
          } else if (active) {
            title = 'Dispenser is in standby';
            detail = 'Scheduled dispensing is paused while the dispenser is in standby. Check the dispenser and contact support before dispensing.';
          } else if (espId != requestId || active != desired) {
            title = 'Dispenser status changing';
            detail = desired
                ? 'Scheduled doses may still run until the dispenser confirms its state. Check the dispenser and contact support.'
                : 'The dispenser has not confirmed that it is ready. Check the dispenser and contact support before relying on scheduled dispensing.';
          }
          if (title != null) {
            return _buildSafetyNoticeCard(
              icon: active == true
                  ? Icons.bedtime_outlined
                  : Icons.warning_amber_rounded,
              accentColor: const Color(0xFFF59E0B),
              title: title,
              detail: detail!,
              secondaryTitle:
                  paused ? 'Automatic dispensing is paused' : null,
              secondaryDetail: paused
                  ? 'The separate safety pause remains active. Inspect the dispenser before reviewing that pause.'
                  : null,
            );
          }
        }
        if (live && pauseReported && !paused) return const SizedBox.shrink();
        if (awaitingResumeHeartbeat) {
          return _buildSafetyNoticeCard(
            icon: Icons.check_circle_outline_rounded,
            accentColor: const Color(0xFF00A36C),
            title: 'Automatic dispensing resumed',
            detail:
                'The dispenser confirmed your review and is syncing its updated status.',
          );
        }
        final supportsResume = HardwareService.supportsScheduleResume(
            device?['firmwareVersion']);
        return _buildSafetyNoticeCard(
          icon: live && paused
              ? Icons.pause_circle_outline_rounded
              : Icons.wifi_off_rounded,
          accentColor: live && paused
              ? const Color(0xFFEF4444)
              : const Color(0xFFF59E0B),
          title: live && paused
              ? 'Automatic dispensing is paused'
              : 'Dispenser status unavailable',
          detail: live && paused
              ? 'Please inspect the last dose and the dispenser before resuming.'
              : 'The current scheduling status is unknown. Check the dispenser and its connection.',
          secondaryTitle: live && paused && !supportsResume
              ? 'Firmware update required'
              : null,
          secondaryDetail: live && paused && !supportsResume
              ? 'Update the dispenser firmware to v3.4.29 or newer to resume from the app.'
              : null,
          action: live && paused && supportsResume
              ? SizedBox(
                  width: double.infinity,
                  child: FilledButton.icon(
                    onPressed: _resumingSchedules ? null : _resumeSchedules,
                    style: FilledButton.styleFrom(
                      backgroundColor: const Color(0xFF00A36C),
                      foregroundColor: Colors.white,
                      padding: const EdgeInsets.symmetric(vertical: 12),
                      shape: RoundedRectangleBorder(
                        borderRadius: BorderRadius.circular(14),
                      ),
                    ),
                    icon: const Icon(Icons.fact_check_outlined, size: 18),
                    label: Text(
                      _resumingSchedules
                          ? 'Waiting for dispenser…'
                          : 'Review and resume',
                      style: const TextStyle(fontWeight: FontWeight.bold),
                    ),
                  ),
                )
              : null,
        );
      },
    );
  }

  void _generateWeekDays() {
    final now = _now;
    final monday = now.subtract(Duration(days: now.weekday - 1));
    _weekDays = List.generate(7, (i) => monday.add(Duration(days: i)));
    final todayIndex = _weekDays.indexWhere(
        (d) => d.year == now.year && d.month == now.month && d.day == now.day);
    if (todayIndex != -1) _selectedDateIndex = todayIndex;
  }

  DateTime get _selectedDate => _weekDays[_selectedDateIndex];

  // ─────────────────────────────────────────────────────────────────────────
  // Medication Schedule Setup (Workflow Step 2: From Configured Inventory)
  // ─────────────────────────────────────────────────────────────────────────

  Future<void> _showMedicationSheet(
      {DocumentSnapshot<Map<String, dynamic>>? editDoc}) async {
    final isEditing = editDoc != null;
    final editData = editDoc?.data();
    final uid = _uid;
    final deviceId = _linkedDeviceId;
    final generation = _scopeGeneration;
    if (!widget.isCaregiver ||
        uid == null ||
        deviceId == null ||
        _resolvingDevice) {
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
        content: Text(
            'Connect your patient\'s dispenser and wait for its inventory to load first.'),
      ));
      return;
    }

    List<QueryDocumentSnapshot<Map<String, dynamic>>> comps =
        _latestCompartmentDocs;
    if (comps.isEmpty && !_isInventoryLoaded) {
      try {
        final snap = await _db
            .collection('compartments')
            .where('patientUid', isEqualTo: uid)
            .where('deviceId', isEqualTo: deviceId)
            .get(const GetOptions(source: Source.server))
            .timeout(widget.loadTimeout);
        if (!mounted || generation != _scopeGeneration || _uid != uid) return;
        comps = _currentDeviceCompartments(snap.docs);
        if (mounted) {
          setState(() {
            _latestCompartmentDocs = comps;
            _isInventoryLoaded = true;
            _inventoryLoadError = null;
          });
        }
      } catch (e) {
        if (mounted) {
          ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
            content: Text(
                'Could not load this dispenser\'s inventory. Open Pill Inventory and tap Retry.'),
          ));
        }
        return;
      }
    }

    // Filter only occupied/configured compartments from Pill Inventory
    // Stock alone does not identify a medication that can be scheduled.
    final availableComps = comps.where((doc) {
      final data = doc.data();
      final name = data['medicationName'];
      final dosage = data['dosage'];
      return name is String && name.trim().isNotEmpty &&
          dosage is String && dosage.trim().isNotEmpty;
    }).toList();

    // Show modal ONLY when ALL pill compartments are empty AND no medication is assigned
    if (availableComps.isEmpty) {
      if (!mounted) return;
      showDialog(
        context: context,
        builder: (ctx) => AlertDialog(
          shape:
              RoundedRectangleBorder(borderRadius: BorderRadius.circular(24)),
          contentPadding: const EdgeInsets.fromLTRB(24, 20, 24, 16),
          title: const Row(
            children: [
              Icon(Icons.inventory_2_outlined, color: Color(0xFFF59E0B)),
              SizedBox(width: 10),
              Expanded(
                child: Text('Inventory Setup Needed',
                    style:
                        TextStyle(fontSize: 18, fontWeight: FontWeight.bold)),
              ),
            ],
          ),
          content: ConstrainedBox(
            constraints: const BoxConstraints(maxWidth: 420),
            child: const SingleChildScrollView(
              child: Text(
                'Before creating a medication schedule, configure at least one compartment with a medication name and dosage in Pill Inventory.',
                style: TextStyle(fontSize: 14, height: 1.45),
              ),
            ),
          ),
          actionsPadding: const EdgeInsets.fromLTRB(16, 0, 16, 16),
          actions: [
            Wrap(
              alignment: WrapAlignment.end,
              spacing: 8,
              runSpacing: 8,
              children: [
                TextButton(
                  onPressed: () => Navigator.pop(ctx),
                  child: const Text('Cancel',
                      style: TextStyle(color: Colors.grey)),
                ),
                ElevatedButton(
                  style: ElevatedButton.styleFrom(
                    backgroundColor: const Color(0xFF00A36C),
                    shape: RoundedRectangleBorder(
                        borderRadius: BorderRadius.circular(16)),
                  ),
                  onPressed: () {
                    Navigator.pop(ctx);
                    setState(() => _selectedSection = 'inventory');
                  },
                  child: const Text('Go to Pill Inventory',
                      style: TextStyle(
                          color: Colors.white, fontWeight: FontWeight.bold)),
                ),
              ],
            ),
          ],
        ),
      );
      return;
    }

    // Determine initial selection
    QueryDocumentSnapshot<Map<String, dynamic>> selectedCompDoc =
        availableComps.first;
    if (isEditing) {
      final existingSlot = _scheduleCompartmentNumber(editData ?? {});
      final match = availableComps
          .where((c) => _compartmentNumber(c) == existingSlot)
          .firstOrNull;
      if (match == null) {
        if (mounted) {
          ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
            content: Text('The scheduled compartment is unavailable. Check Pill Inventory before editing this schedule.'),
          ));
        }
        return;
      }
      selectedCompDoc = match;
    }

    String selectedCompCode = 'C${_compartmentNumber(selectedCompDoc)}';
    String medName = selectedCompDoc.data()['medicationName'] ?? '';
    String dosage = selectedCompDoc.data()['dosage'] as String;

    final existingTime = editData?['scheduledTime'];
    if (isEditing && existingTime is! Timestamp) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
          content: Text('The saved schedule date is unavailable. Check the schedule before editing.'),
        ));
      }
      return;
    }
    DateTime selectedScheduleDate = isEditing && existingTime is Timestamp
        ? existingTime.toDate()
        : _selectedDate;
    TimeOfDay selectedTime = TimeOfDay(
      hour: editData?['scheduledTime'] != null
          ? (editData!['scheduledTime'] as Timestamp).toDate().hour
          : 8,
      minute: editData?['scheduledTime'] != null
          ? (editData!['scheduledTime'] as Timestamp).toDate().minute
          : 0,
    );
    String selectedFreq = editData?['frequency'] ?? 'Daily';

    if (!mounted) return;

    final cardBgColor = Theme.of(context).colorScheme.surface;
    final primaryTextColor = Theme.of(context).colorScheme.onSurface;
    final secondaryTextColor = primaryTextColor.withValues(alpha: 0.65);
    bool isSaving = false;
    final newScheduleReference =
        isEditing ? null : _db.collection('schedules').doc();

    showModalBottomSheet(
      context: context,
      isScrollControlled: true,
      backgroundColor: Colors.transparent,
      builder: (ctx) => StatefulBuilder(
        builder: (ctx, setSheetState) => Container(
          padding: EdgeInsets.fromLTRB(
              24, 24, 24, MediaQuery.of(ctx).viewInsets.bottom + 24),
          decoration: BoxDecoration(
            color: cardBgColor,
            borderRadius: const BorderRadius.vertical(top: Radius.circular(28)),
          ),
          child: SingleChildScrollView(
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  mainAxisAlignment: MainAxisAlignment.spaceBetween,
                  children: [
                    Text(
                      isEditing ? 'Edit Schedule' : 'Schedule Medication',
                      style: TextStyle(
                          fontSize: 22,
                          fontWeight: FontWeight.bold,
                          color: primaryTextColor),
                    ),
                    if (isEditing)
                      IconButton(
                        icon: const Icon(Icons.delete_outline_rounded,
                            color: Color(0xFFEF4444)),
                        tooltip: 'Delete Schedule',
                        onPressed: () async {
                          final confirm = await showDialog<bool>(
                            context: ctx,
                            builder: (dialogCtx) => AlertDialog(
                              shape: RoundedRectangleBorder(
                                  borderRadius: BorderRadius.circular(20)),
                              title: const Text('Delete Schedule?'),
                              content:
                                  Text('Remove $medName from this schedule?'),
                              actions: [
                                TextButton(
                                    onPressed: () =>
                                        Navigator.pop(dialogCtx, false),
                                    child: const Text('Cancel')),
                                ElevatedButton(
                                  style: ElevatedButton.styleFrom(
                                      backgroundColor: const Color(0xFFEF4444)),
                                  onPressed: () =>
                                      Navigator.pop(dialogCtx, true),
                                  child: const Text('Delete',
                                      style: TextStyle(color: Colors.white)),
                                ),
                              ],
                            ),
                          );
                          if (confirm == true) {
                            final deleted = await _deleteSchedule(editDoc);
                            if (deleted && ctx.mounted) Navigator.pop(ctx);
                          }
                        },
                      )
                    else
                      IconButton(
                        icon: const Icon(Icons.close_rounded),
                        onPressed: () => Navigator.pop(ctx),
                      ),
                  ],
                ),
                const SizedBox(height: 8),
                Text(
                  'Schedules reference configured medications directly from your Pill Inventory.',
                  style: TextStyle(fontSize: 13, color: secondaryTextColor),
                ),
                const SizedBox(height: 20),

                // Compartment Selection Dropdown (Only occupied compartments selectable)
                Text('Select Compartment',
                    style: TextStyle(
                        fontSize: 13,
                        fontWeight: FontWeight.w600,
                        color: secondaryTextColor)),
                const SizedBox(height: 6),
                DropdownButtonFormField<String>(
                  initialValue: selectedCompCode,
                  isExpanded: true,
                  dropdownColor: cardBgColor,
                  style: TextStyle(color: primaryTextColor, fontSize: 15),
                  decoration: InputDecoration(
                    prefixIcon:
                        const Icon(LucideIcons.boxes, color: Color(0xFF00A36C)),
                    border: OutlineInputBorder(
                        borderRadius: BorderRadius.circular(16)),
                  ),
                  items: availableComps.map((c) {
                    final cData = c.data();
                    final cNum = _compartmentNumber(c);
                    final code = 'C$cNum';
                    final name = cData['medicationName'] ?? 'Medication';
                    final dose = cData['dosage'] ?? '';
                    final label =
                        '$code: $name${dose.isNotEmpty ? ' ($dose)' : ''}';
                    return DropdownMenuItem<String>(
                      value: code,
                      child: Text(label,
                          style: TextStyle(
                              color: primaryTextColor,
                              fontWeight: FontWeight.w600)),
                    );
                  }).toList(),
                  onChanged: (val) {
                    if (val != null) {
                      setSheetState(() {
                        selectedCompCode = val;
                        final match = availableComps.firstWhere(
                          (c) => 'C${_compartmentNumber(c)}' == val,
                        );
                        selectedCompDoc = match;
                        medName = match.data()['medicationName'] ?? '';
                        dosage = match.data()['dosage'] as String;
                      });
                    }
                  },
                ),

                const SizedBox(height: 16),

                // Auto-populated Medication Details Card
                Container(
                  padding: const EdgeInsets.all(16),
                  decoration: BoxDecoration(
                    color: const Color(0xFF00A36C).withValues(alpha: 0.08),
                    borderRadius: BorderRadius.circular(18),
                    border: Border.all(
                        color: const Color(0xFF00A36C).withValues(alpha: 0.2)),
                  ),
                  child: Row(
                    children: [
                      Container(
                        width: 44,
                        height: 44,
                        decoration: BoxDecoration(
                          color:
                              const Color(0xFF00A36C).withValues(alpha: 0.15),
                          shape: BoxShape.circle,
                        ),
                        child: const Icon(LucideIcons.pill,
                            color: Color(0xFF00A36C), size: 22),
                      ),
                      const SizedBox(width: 14),
                      Expanded(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(
                              medName,
                              style: TextStyle(
                                  fontSize: 16,
                                  fontWeight: FontWeight.bold,
                                  color: primaryTextColor),
                            ),
                            const SizedBox(height: 2),
                            Text(
                              'Dosage: $dosage · Slot $selectedCompCode',
                              style: const TextStyle(
                                  fontSize: 13,
                                  color: Color(0xFF00A36C),
                                  fontWeight: FontWeight.w600),
                            ),
                          ],
                        ),
                      ),
                    ],
                  ),
                ),

                const SizedBox(height: 16),

                // Frequency selection
                Text('Administration Frequency',
                    style: TextStyle(
                        fontSize: 13,
                        fontWeight: FontWeight.w600,
                        color: secondaryTextColor)),
                const SizedBox(height: 6),
                DropdownButtonFormField<String>(
                  initialValue: selectedFreq,
                  dropdownColor: cardBgColor,
                  style: TextStyle(color: primaryTextColor),
                  decoration: InputDecoration(
                    prefixIcon: const Icon(LucideIcons.repeat,
                        color: Color(0xFF00A36C)),
                    border: OutlineInputBorder(
                        borderRadius: BorderRadius.circular(16)),
                  ),
                  items: const [
                    DropdownMenuItem(value: 'Daily', child: Text('Daily')),
                    DropdownMenuItem(value: 'Weekly', child: Text('Weekly')),
                    DropdownMenuItem(value: 'Once', child: Text('Once')),
                  ],
                  onChanged: (val) => setSheetState(() => selectedFreq = val!),
                ),

                const SizedBox(height: 16),

                Text('Start Date',
                    style: TextStyle(
                        fontSize: 13,
                        fontWeight: FontWeight.w600,
                        color: secondaryTextColor)),
                const SizedBox(height: 6),
                OutlinedButton.icon(
                  onPressed: () async {
                    final picked = await showDatePicker(
                      context: ctx,
                      initialDate: selectedScheduleDate,
                      firstDate: selectedScheduleDate.year < 2000
                          ? DateTime(selectedScheduleDate.year)
                          : DateTime(2000),
                      lastDate: selectedScheduleDate.year > 2100
                          ? DateTime(selectedScheduleDate.year, 12, 31)
                          : DateTime(2100, 12, 31),
                    );
                    if (picked != null && ctx.mounted) {
                      setSheetState(() => selectedScheduleDate = picked);
                    }
                  },
                  icon: const Icon(Icons.calendar_today_outlined),
                  label: Text('Date: ${DateFormat.yMMMd().format(selectedScheduleDate)}'),
                ),
                const SizedBox(height: 16),

                // Scheduled Time Picker
                Text('Scheduled Time',
                    style: TextStyle(
                        fontSize: 13,
                        fontWeight: FontWeight.w600,
                        color: secondaryTextColor)),
                const SizedBox(height: 6),
                InkWell(
                  onTap: () async {
                    final picked = await showTimePicker(
                      context: ctx,
                      initialTime: selectedTime,
                    );
                    if (picked != null) {
                      setSheetState(() => selectedTime = picked);
                    }
                  },
                  borderRadius: BorderRadius.circular(16),
                  child: Container(
                    padding: const EdgeInsets.symmetric(
                        horizontal: 16, vertical: 14),
                    decoration: BoxDecoration(
                      border: Border.all(color: Colors.grey.shade400),
                      borderRadius: BorderRadius.circular(16),
                    ),
                    child: Row(
                      mainAxisAlignment: MainAxisAlignment.spaceBetween,
                      children: [
                        Row(
                          children: [
                            const Icon(Icons.access_time_rounded,
                                color: Color(0xFF00A36C)),
                            const SizedBox(width: 12),
                            Text(
                              'Time: ${selectedTime.format(ctx)}',
                              style: TextStyle(
                                  fontSize: 15,
                                  fontWeight: FontWeight.w600,
                                  color: primaryTextColor),
                            ),
                          ],
                        ),
                        Icon(Icons.arrow_drop_down_rounded,
                            color: secondaryTextColor),
                      ],
                    ),
                  ),
                ),

                const SizedBox(height: 24),

                // Confirm and Save Button
                SizedBox(
                  width: double.infinity,
                  height: 52,
                  child: ElevatedButton(
                    style: ElevatedButton.styleFrom(
                      backgroundColor: const Color(0xFF00A36C),
                      shape: RoundedRectangleBorder(
                          borderRadius: BorderRadius.circular(26)),
                      elevation: 0,
                    ),
                    onPressed: isSaving
                        ? null
                        : () async {
                            if (_uid != uid ||
                                _linkedDeviceId != deviceId ||
                                generation != _scopeGeneration) {
                              return;
                            }

                            // Step 3: Confirmation Summary Dialog
                            final confirmed = await showDialog<bool>(
                              context: ctx,
                              builder: (confirmCtx) => AlertDialog(
                                shape: RoundedRectangleBorder(
                                    borderRadius: BorderRadius.circular(24)),
                                title: const Row(
                                  children: [
                                    Icon(LucideIcons.calendarCheck,
                                        color: Color(0xFF00A36C)),
                                    SizedBox(width: 10),
                                    Expanded(child: Text('Confirm Schedule')),
                                  ],
                                ),
                                content: Column(
                                  mainAxisSize: MainAxisSize.min,
                                  crossAxisAlignment: CrossAxisAlignment.start,
                                  children: [
                                    const Text(
                                        'Please review the schedule details before saving:'),
                                    const SizedBox(height: 14),
                                    _summaryRow('Medication', medName),
                                    _summaryRow('Dosage', dosage),
                                    _summaryRow(
                                        'Compartment', selectedCompCode),
                                    _summaryRow('Date',
                                        DateFormat.yMMMd().format(selectedScheduleDate)),
                                    _summaryRow('Time',
                                        selectedTime.format(confirmCtx)),
                                    _summaryRow('Frequency', selectedFreq),
                                  ],
                                ),
                                actions: [
                                  TextButton(
                                    onPressed: () =>
                                        Navigator.pop(confirmCtx, false),
                                    child: const Text('Cancel',
                                        style: TextStyle(color: Colors.grey)),
                                  ),
                                  ElevatedButton(
                                    style: ElevatedButton.styleFrom(
                                      backgroundColor: const Color(0xFF00A36C),
                                      shape: RoundedRectangleBorder(
                                          borderRadius:
                                              BorderRadius.circular(14)),
                                    ),
                                    onPressed: () =>
                                        Navigator.pop(confirmCtx, true),
                                    child: const Text('Confirm & Save',
                                        style: TextStyle(
                                            color: Colors.white,
                                            fontWeight: FontWeight.bold)),
                                  ),
                                ],
                              ),
                            );

                            if (confirmed != true) return;
                            if (!ctx.mounted ||
                                _uid != uid ||
                                _linkedDeviceId != deviceId ||
                                generation != _scopeGeneration) {
                              return;
                            }

                            final latest = _latestCompartmentDocs
                                .where((doc) => doc.reference.path == selectedCompDoc.reference.path &&
                                    'C${_compartmentNumber(doc)}' == selectedCompCode)
                                .firstOrNull;
                            if (!_isInventoryLoaded || latest == null ||
                                latest.data()['medicationName'] != medName ||
                                latest.data()['dosage'] != dosage) {
                              if (mounted) {
                                ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
                                  content: Text('Pill inventory changed. Reopen the schedule and review the medication and dosage.'),
                                ));
                              }
                              return;
                            }

                            setSheetState(() => isSaving = true);

                            final scheduledDateTime = DateTime(
                              selectedScheduleDate.year,
                              selectedScheduleDate.month,
                              selectedScheduleDate.day,
                              selectedTime.hour,
                              selectedTime.minute,
                            );

                            final slotNum =
                                selectedCompCode.replaceAll(RegExp(r'\D'), '');

                            final docData = <String, dynamic>{
                              'patientUid': uid,
                              'patientId': uid,
                              'deviceId': deviceId,
                              'medicationName': medName,
                              'dosage': dosage,
                              'compartment': 'Compartment $slotNum',
                              'compCode': selectedCompCode,
                              'scheduledTime':
                                  Timestamp.fromDate(scheduledDateTime),
                              'frequency': selectedFreq,
                              'status': 'Upcoming',
                              'isActive': true,
                              'updatedAt': FieldValue.serverTimestamp(),
                            };

                            try {
                              if (isEditing) {
                                await editDoc.reference
                                    .update(docData)
                                    .timeout(widget.loadTimeout);
                              } else {
                                docData['createdAt'] =
                                    FieldValue.serverTimestamp();
                                await newScheduleReference!
                                    .set(docData)
                                    .timeout(widget.loadTimeout);
                              }

                              if (deviceId.isNotEmpty && uid.isNotEmpty) {
                                unawaited((widget.hardwareService ??
                                        HardwareService.instance)
                                    .sendCommand(
                                  deviceId: deviceId,
                                  expectedPatientUid: uid,
                                  type: 'sync',
                                ).catchError((_) =>
                                        const HardwareCommandResult('', <String, dynamic>{})));
                              }

                              if (ctx.mounted) {
                                Navigator.pop(ctx);
                              }
                              if (mounted) {
                                ScaffoldMessenger.of(context).showSnackBar(
                                  SnackBar(
                                    content: Text(isEditing
                                        ? '$medName schedule updated!'
                                        : '$medName schedule created for $selectedCompCode!'),
                                    backgroundColor: const Color(0xFF00A36C),
                                    behavior: SnackBarBehavior.floating,
                                    shape: RoundedRectangleBorder(
                                        borderRadius:
                                            BorderRadius.circular(16)),
                                  ),
                                );
                              }
                            } catch (e) {
                              if (ctx.mounted) {
                                setSheetState(() => isSaving = false);
                              }
                              if (mounted) {
                                ScaffoldMessenger.of(context).showSnackBar(
                                  SnackBar(
                                    content:
                                        Text('Failed to save schedule: $e'),
                                    backgroundColor: const Color(0xFFEF4444),
                                  ),
                                );
                              }
                            }
                          },
                    child: isSaving
                        ? const SmartDoseLoading(size: 32, color: Colors.white)
                        : Text(
                            isEditing ? 'Update Schedule' : 'Save Schedule',
                            style: const TextStyle(
                                fontSize: 16,
                                fontWeight: FontWeight.bold,
                                color: Colors.white),
                          ),
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _summaryRow(String label, String value) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 3),
      child: Row(
        mainAxisAlignment: MainAxisAlignment.spaceBetween,
        children: [
          Text(label, style: const TextStyle(fontSize: 13, color: Colors.grey)),
          Text(value,
              style:
                  const TextStyle(fontSize: 13, fontWeight: FontWeight.bold)),
        ],
      ),
    );
  }

  Future<bool> _deleteSchedule(
      DocumentSnapshot<Map<String, dynamic>> doc) async {
    if (!widget.isCaregiver ||
        doc.data()?['patientUid'] != _uid ||
        doc.data()?['deviceId'] != _linkedDeviceId) {
      return false;
    }
    final medName = doc.data()?['medicationName'] ?? 'Medication';
    try {
      await doc.reference.delete().timeout(widget.loadTimeout);
      final devId = _linkedDeviceId;
      final patientUid = _uid;
      if (devId != null &&
          patientUid != null &&
          devId.isNotEmpty &&
          patientUid.isNotEmpty) {
        unawaited((widget.hardwareService ?? HardwareService.instance)
            .sendCommand(
          deviceId: devId,
          expectedPatientUid: patientUid,
          type: 'sync',
        ).catchError((_) =>
                const HardwareCommandResult('', <String, dynamic>{})));
      }
    } catch (error) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
          content: Text(
              'Could not remove the schedule. Check your connection and try again.'),
        ));
      }
      return false;
    }
    if (mounted) {
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text('$medName schedule removed.'),
          backgroundColor: const Color(0xFFEF4444),
          behavior: SnackBarBehavior.floating,
          shape:
              RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
        ),
      );
    }
    return true;
  }

  void _showReadOnlyMedicationDetails(
      DocumentSnapshot<Map<String, dynamic>> doc) {
    final data = doc.data() ?? {};
    final name = data['medicationName'] ?? 'Medication';
    final dosage = data['dosage'] ?? '';
    final comp = data['compartment'] ?? 'Compartment 1';
    final freq = data['frequency'] ?? 'Daily';
    final ts = data['scheduledTime'] as Timestamp?;
    final date = ts?.toDate();
    final timeStr = date != null ? DateFormat('hh:mm a').format(date) : '--:--';
    final cardBgColor = Theme.of(context).colorScheme.surface;
    final primaryTextColor = Theme.of(context).colorScheme.onSurface;
    final secondaryTextColor = primaryTextColor.withValues(alpha: 0.65);

    showModalBottomSheet(
      context: context,
      backgroundColor: Colors.transparent,
      builder: (ctx) => Container(
        padding: const EdgeInsets.fromLTRB(24, 20, 24, 32),
        decoration: BoxDecoration(
          color: cardBgColor,
          borderRadius: const BorderRadius.vertical(top: Radius.circular(28)),
        ),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Center(
              child: Container(
                width: 40,
                height: 4,
                decoration: BoxDecoration(
                  color: primaryTextColor.withValues(alpha: 0.2),
                  borderRadius: BorderRadius.circular(2),
                ),
              ),
            ),
            const SizedBox(height: 18),
            Row(
              children: [
                Container(
                  width: 48,
                  height: 48,
                  decoration: BoxDecoration(
                    color: const Color(0xFF00A36C).withValues(alpha: 0.12),
                    shape: BoxShape.circle,
                  ),
                  child: const Icon(LucideIcons.pill,
                      color: Color(0xFF00A36C), size: 24),
                ),
                const SizedBox(width: 14),
                Expanded(
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(name,
                          style: TextStyle(
                              fontSize: 20,
                              fontWeight: FontWeight.bold,
                              color: primaryTextColor)),
                      if (dosage.isNotEmpty)
                        Text(dosage,
                            style: TextStyle(
                                fontSize: 14, color: secondaryTextColor)),
                    ],
                  ),
                ),
              ],
            ),
            const SizedBox(height: 20),
            _summaryRow('Dispenser Slot', comp),
            _summaryRow('Scheduled Time', timeStr),
            _summaryRow('Frequency', freq),
            const SizedBox(height: 24),
            SizedBox(
              width: double.infinity,
              height: 48,
              child: OutlinedButton(
                onPressed: () => Navigator.pop(ctx),
                style: OutlinedButton.styleFrom(
                  shape: RoundedRectangleBorder(
                      borderRadius: BorderRadius.circular(24)),
                  side: const BorderSide(color: Color(0xFF00A36C), width: 1.5),
                ),
                child: const Text('Close',
                    style: TextStyle(
                        color: Color(0xFF00A36C),
                        fontWeight: FontWeight.bold,
                        fontSize: 15)),
              ),
            ),
          ],
        ),
      ),
    );
  }

  // ─────────────────────────────────────────────────────────────────────────
  // Unified Pill Inventory: Refill & Compartment Configuration
  // ─────────────────────────────────────────────────────────────────────────

  Future<bool> _saveCompartmentChanges(
    int compNum,
    DocumentReference? existingReference,
    Map<String, dynamic> changes,
  ) async {
    final uid = _uid;
    final deviceId = _linkedDeviceId;
    if (!widget.isCaregiver || uid == null) return false;
    if (deviceId == null || deviceId.isEmpty || !_isInventoryLoaded) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(
              content: Text(
                  'Connect your patient\'s dispenser before configuring its inventory.')),
        );
      }
      return false;
    }
    if (existingReference != null &&
        !_latestCompartmentDocs.any((doc) =>
            doc.reference.path == existingReference.path &&
            _compartmentNumber(doc) == compNum &&
            doc.data()['patientUid'] == uid &&
            doc.data()['deviceId'] == deviceId)) {
      return false;
    }
    try {
      final reference = existingReference ??
          _db
              .collection('compartments')
              .doc(compartmentDocumentId(deviceId, compNum));
      await reference.set({
        ...changes,
        'compartmentNumber': compNum,
        'patientUid': uid,
        'deviceId': deviceId,
      }, SetOptions(merge: true)).timeout(widget.loadTimeout);
      return true;
    } catch (error) {
      if (mounted) {
        final message = error is FirebaseException &&
                error.code == 'permission-denied'
            ? 'Inventory access is unavailable. Make sure your patient has accepted your caregiver connection, then try again.'
            : 'Could not save the compartment. Check your connection and try again.';
        ScaffoldMessenger.of(context)
            .showSnackBar(SnackBar(content: Text(message)));
      }
      return false;
    }
  }

  Future<void> _refillCompartment(BuildContext context, int compNum,
      Map<String, dynamic> data, DocumentReference? ref) async {
    final generation = _scopeGeneration;
    final name = (data['medicationName'] as String? ?? '').trim();
    if (name.isEmpty || ref == null) return;
    final maxCapacity = data['maxCapacity'] as int? ?? 20;

    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(24)),
        title: const Row(
          children: [
            Icon(Icons.refresh_rounded, color: Color(0xFF00A36C)),
            SizedBox(width: 10),
            Expanded(child: Text('Confirm Refill')),
          ],
        ),
        content: Column(
          mainAxisSize: MainAxisSize.min,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Text('Are you sure you want to refill Compartment C$compNum?'),
            const SizedBox(height: 12),
            _summaryRow('Compartment', 'Slot C$compNum'),
            _summaryRow('Medication', name),
            _summaryRow('Refill to', '$maxCapacity pills (Full Capacity)'),
          ],
        ),
        actions: [
          TextButton(
              onPressed: () => Navigator.pop(ctx, false),
              child:
                  const Text('Cancel', style: TextStyle(color: Colors.grey))),
          ElevatedButton(
            style: ElevatedButton.styleFrom(
              backgroundColor: const Color(0xFF00A36C),
              shape: RoundedRectangleBorder(
                  borderRadius: BorderRadius.circular(14)),
            ),
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('Confirm Refill',
                style: TextStyle(
                    color: Colors.white, fontWeight: FontWeight.bold)),
          ),
        ],
      ),
    );

    if (confirmed != true || generation != _scopeGeneration) return;

    final uid = _uid;
    if (uid == null) return;

    final saved = await _saveCompartmentChanges(compNum, ref, {
      'stockCount': maxCapacity,
      'lastRefilledAt': FieldValue.serverTimestamp(),
      'updatedAt': FieldValue.serverTimestamp(),
    });
    if (!saved) return;

    if (context.mounted) {
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text(
              'Compartment C$compNum ($name) refilled to $maxCapacity pills!'),
          backgroundColor: const Color(0xFF00A36C),
          behavior: SnackBarBehavior.floating,
          shape:
              RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
        ),
      );
    }
  }

  Future<void> _showUpdateMedNameSheet(BuildContext context, int compNum,
      Map<String, dynamic> data, DocumentReference? ref) async {
    final generation = _scopeGeneration;
    final nameCtrl = TextEditingController(text: data['medicationName'] ?? '');
    final doseCtrl = TextEditingController(text: data['dosage'] ?? '');
    final stockCtrl =
        TextEditingController(text: (data['stockCount'] ?? 0).toString());
    final maxCtrl =
        TextEditingController(text: (data['maxCapacity'] ?? 20).toString());

    final theme = Theme.of(context);
    final cardBgColor = theme.cardTheme.color ?? theme.colorScheme.surface;
    final primaryTextColor = theme.colorScheme.onSurface;
    final secondaryTextColor = primaryTextColor.withValues(alpha: 0.65);

    await showModalBottomSheet(
      context: context,
      isScrollControlled: true,
      backgroundColor: Colors.transparent,
      builder: (ctx) => Container(
        padding: EdgeInsets.fromLTRB(
            24, 24, 24, MediaQuery.of(ctx).viewInsets.bottom + 24),
        decoration: BoxDecoration(
          color: cardBgColor,
          borderRadius: const BorderRadius.vertical(top: Radius.circular(28)),
        ),
        child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                mainAxisAlignment: MainAxisAlignment.spaceBetween,
                children: [
                  Text(
                    'Configure Compartment C$compNum',
                    style: TextStyle(
                        fontSize: 20,
                        fontWeight: FontWeight.bold,
                        color: primaryTextColor),
                  ),
                  IconButton(
                    icon: const Icon(Icons.close_rounded),
                    onPressed: () => Navigator.pop(ctx),
                  ),
                ],
              ),
              Text(
                'Assign medication details and capacity for dispenser slot C$compNum',
                style: TextStyle(fontSize: 13, color: secondaryTextColor),
              ),
              const SizedBox(height: 18),
              TextField(
                controller: nameCtrl,
                style: TextStyle(color: primaryTextColor),
                decoration: InputDecoration(
                  labelText: 'Medication Name',
                  hintText: 'e.g. Amoxicillin',
                  prefixIcon: const Icon(Icons.medication_outlined,
                      color: Color(0xFF00A36C)),
                  border: OutlineInputBorder(
                      borderRadius: BorderRadius.circular(16)),
                ),
              ),
              const SizedBox(height: 14),
              TextField(
                controller: doseCtrl,
                style: TextStyle(color: primaryTextColor),
                decoration: InputDecoration(
                  labelText: 'Dosage Details',
                  hintText: 'e.g. 500 mg, 1 tablet',
                  prefixIcon:
                      const Icon(LucideIcons.pill, color: Color(0xFF00A36C)),
                  border: OutlineInputBorder(
                      borderRadius: BorderRadius.circular(16)),
                ),
              ),
              const SizedBox(height: 14),
              Row(
                children: [
                  Expanded(
                    child: TextField(
                      controller: stockCtrl,
                      keyboardType: TextInputType.number,
                      style: TextStyle(color: primaryTextColor),
                      decoration: InputDecoration(
                        labelText: 'Current Stock',
                        prefixIcon: const Icon(Icons.inventory_rounded,
                            color: Color(0xFF00A36C)),
                        border: OutlineInputBorder(
                            borderRadius: BorderRadius.circular(16)),
                      ),
                    ),
                  ),
                  const SizedBox(width: 12),
                  Expanded(
                    child: TextField(
                      controller: maxCtrl,
                      keyboardType: TextInputType.number,
                      style: TextStyle(color: primaryTextColor),
                      decoration: InputDecoration(
                        labelText: 'Max Capacity',
                        prefixIcon: const Icon(Icons.numbers_rounded,
                            color: Color(0xFF00A36C)),
                        border: OutlineInputBorder(
                            borderRadius: BorderRadius.circular(16)),
                      ),
                    ),
                  ),
                ],
              ),
              const SizedBox(height: 24),
              SizedBox(
                width: double.infinity,
                height: 52,
                child: ElevatedButton(
                  style: ElevatedButton.styleFrom(
                    backgroundColor: const Color(0xFF00A36C),
                    shape: RoundedRectangleBorder(
                        borderRadius: BorderRadius.circular(26)),
                    elevation: 0,
                  ),
                  onPressed: () async {
                    final newName = nameCtrl.text.trim();
                    final newDose = doseCtrl.text.trim();
                    final stock = int.tryParse(stockCtrl.text.trim());
                    final maxCap = int.tryParse(maxCtrl.text.trim());

                    if (newName.isEmpty) {
                      ScaffoldMessenger.of(ctx).showSnackBar(
                        const SnackBar(
                            content: Text('Medication name is required.')),
                      );
                      return;
                    }
                    if (newDose.isEmpty ||
                        stock == null ||
                        maxCap == null ||
                        stock < 0 ||
                        maxCap < 1 ||
                        stock > maxCap) {
                      ScaffoldMessenger.of(ctx).showSnackBar(const SnackBar(
                        content: Text(
                            'Enter dosage details, a positive capacity, and a stock count from 0 to that capacity.'),
                      ));
                      return;
                    }

                    // Confirmation Dialog Before Saving Important Inventory Changes
                    final confirmed = await showDialog<bool>(
                      context: ctx,
                      builder: (confirmCtx) => AlertDialog(
                        shape: RoundedRectangleBorder(
                            borderRadius: BorderRadius.circular(24)),
                        title: const Row(
                          children: [
                            Icon(Icons.check_circle_outline_rounded,
                                color: Color(0xFF00A36C)),
                            SizedBox(width: 10),
                            Expanded(child: Text('Confirm Assignment')),
                          ],
                        ),
                        content: Column(
                          mainAxisSize: MainAxisSize.min,
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            const Text(
                                'Please confirm the compartment changes:'),
                            const SizedBox(height: 12),
                            _summaryRow('Compartment', 'Slot C$compNum'),
                            _summaryRow('Medication', newName),
                            _summaryRow('Dosage', newDose),
                            _summaryRow(
                                'Stock Count', '$stock / $maxCap pills'),
                          ],
                        ),
                        actions: [
                          TextButton(
                              onPressed: () => Navigator.pop(confirmCtx, false),
                              child: const Text('Cancel',
                                  style: TextStyle(color: Colors.grey))),
                          ElevatedButton(
                            style: ElevatedButton.styleFrom(
                              backgroundColor: const Color(0xFF00A36C),
                              shape: RoundedRectangleBorder(
                                  borderRadius: BorderRadius.circular(14)),
                            ),
                            onPressed: () => Navigator.pop(confirmCtx, true),
                            child: const Text('Save Changes',
                                style: TextStyle(
                                    color: Colors.white,
                                    fontWeight: FontWeight.bold)),
                          ),
                        ],
                      ),
                    );

                    if (confirmed != true || generation != _scopeGeneration) {
                      return;
                    }

                    final uid = _uid;
                    if (uid == null) return;

                    final updateMap = <String, dynamic>{
                      'compartmentNumber': compNum,
                      'medicationName': newName,
                      'dosage': newDose,
                      'stockCount': stock,
                      'maxCapacity': maxCap,
                      'patientUid': uid,
                      'updatedAt': FieldValue.serverTimestamp(),
                    };

                    final saved =
                        await _saveCompartmentChanges(compNum, ref, updateMap);
                    if (!saved) return;

                    if (ctx.mounted) Navigator.pop(ctx);
                    if (context.mounted) {
                      ScaffoldMessenger.of(context).showSnackBar(
                        SnackBar(
                          content: Text(
                              'Compartment C$compNum configured with $newName!'),
                          backgroundColor: const Color(0xFF00A36C),
                          behavior: SnackBarBehavior.floating,
                          shape: RoundedRectangleBorder(
                              borderRadius: BorderRadius.circular(16)),
                        ),
                      );
                    }
                  },
                  child: const Text('Save Compartment Details',
                      style: TextStyle(
                          fontSize: 16,
                          fontWeight: FontWeight.bold,
                          color: Colors.white)),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }

  // ─────────────────────────────────────────────────────────────────────────
  // Tab Selector: Visually Identical to History Tab (Today, Week, Month)
  // ─────────────────────────────────────────────────────────────────────────

  Widget _buildSectionSegmentedControl() {
    final theme = Theme.of(context);
    final cardBgColor = theme.cardTheme.color ?? theme.colorScheme.surface;
    final primaryTextColor = theme.colorScheme.onSurface;
    final secondaryTextColor = primaryTextColor.withValues(alpha: 0.65);

    final isSchedule = _selectedSection == 'schedule';
    final alignmentX = isSchedule ? -1.0 : 1.0;

    return Container(
      height: 52,
      padding: const EdgeInsets.all(4),
      decoration: BoxDecoration(
        color: cardBgColor,
        borderRadius: BorderRadius.circular(30),
        boxShadow: [
          BoxShadow(
            color: Colors.black.withValues(
                alpha: theme.brightness == Brightness.dark ? 0.2 : 0.03),
            blurRadius: 10,
          ),
        ],
      ),
      child: Stack(
        children: [
          // Sliding Green Pill Background Indicator (identical to history_tab)
          AnimatedAlign(
            duration: const Duration(milliseconds: 300),
            curve: Curves.fastOutSlowIn,
            alignment: Alignment(alignmentX, 0.0),
            child: FractionallySizedBox(
              widthFactor: 0.5,
              heightFactor: 1.0,
              child: Container(
                decoration: BoxDecoration(
                  gradient: const LinearGradient(
                    begin: Alignment.centerLeft,
                    end: Alignment.centerRight,
                    colors: [Color(0xFF00C882), Color(0xFF00A36C)],
                  ),
                  borderRadius: BorderRadius.circular(26),
                  boxShadow: [
                    BoxShadow(
                      color: const Color(0xFF00A36C).withValues(alpha: 0.35),
                      blurRadius: 8,
                      offset: const Offset(0, 2),
                    ),
                  ],
                ),
              ),
            ),
          ),

          // Options Row
          Row(
            children: [
              Expanded(
                child: GestureDetector(
                  behavior: HitTestBehavior.opaque,
                  onTap: () => setState(() => _selectedSection = 'schedule'),
                  child: Center(
                    child: Row(
                      mainAxisAlignment: MainAxisAlignment.center,
                      children: [
                        Icon(
                          LucideIcons.calendarDays,
                          size: 16,
                          color: isSchedule ? Colors.white : secondaryTextColor,
                        ),
                        const SizedBox(width: 8),
                        AnimatedDefaultTextStyle(
                          duration: const Duration(milliseconds: 250),
                          style: TextStyle(
                            fontSize: 14,
                            fontWeight: FontWeight.bold,
                            fontFamily: theme.textTheme.bodyMedium?.fontFamily,
                            color:
                                isSchedule ? Colors.white : secondaryTextColor,
                          ),
                          child: const Text('Schedule'),
                        ),
                      ],
                    ),
                  ),
                ),
              ),
              Expanded(
                child: GestureDetector(
                  behavior: HitTestBehavior.opaque,
                  onTap: () => setState(() => _selectedSection = 'inventory'),
                  child: Center(
                    child: Row(
                      mainAxisAlignment: MainAxisAlignment.center,
                      children: [
                        Icon(
                          LucideIcons.boxes,
                          size: 16,
                          color:
                              !isSchedule ? Colors.white : secondaryTextColor,
                        ),
                        const SizedBox(width: 8),
                        AnimatedDefaultTextStyle(
                          duration: const Duration(milliseconds: 250),
                          style: TextStyle(
                            fontSize: 14,
                            fontWeight: FontWeight.bold,
                            fontFamily: theme.textTheme.bodyMedium?.fontFamily,
                            color:
                                !isSchedule ? Colors.white : secondaryTextColor,
                          ),
                          child: const Text('Pill Inventory'),
                        ),
                      ],
                    ),
                  ),
                ),
              ),
            ],
          ),
        ],
      ),
    );
  }

  // ─────────────────────────────────────────────────────────────────────────
  // Pill Inventory Content (All 10 Compartments Displayed Consistently)
  // ─────────────────────────────────────────────────────────────────────────

  Widget _buildInventoryContent() {
    final theme = Theme.of(context);
    final isDark = theme.brightness == Brightness.dark;
    final cardBgColor = theme.cardTheme.color ?? theme.colorScheme.surface;
    final primaryTextColor = theme.colorScheme.onSurface;
    final secondaryTextColor = primaryTextColor.withValues(alpha: 0.65);

    if (_resolvingDevice) return _buildDataLoading();
    if (_inventoryLoadError != null) {
      return _buildDataError(
          'Could not load pill inventory', _inventoryLoadError);
    }
    if (_compartmentsStream == null) return _buildConnectionNotice();
    if (!_isInventoryLoaded) return _buildDataLoading();
    final rawDocs = _latestCompartmentDocs;

    // Map existing compartment docs by compartment number (1..10)
    final Map<int, QueryDocumentSnapshot<Map<String, dynamic>>> docMap = {};
    for (final doc in rawDocs) {
      final numVal = _compartmentNumber(doc);
      if (numVal != null) {
        docMap[numVal] = doc;
      }
    }

    // Calculate summary across all 10 slots
    int occupiedCount = 0;
    int lowCount = 0;
    int emptyCount = 0;

    for (int i = 1; i <= 10; i++) {
      final doc = docMap[i];
      final data = doc?.data();
      final name = (data?['medicationName'] as String? ?? '').trim();
      final stock = (data?['stockCount'] as int? ?? 0);
      if (name.isNotEmpty) {
        occupiedCount++;
        if (stock == 0) {
          emptyCount++;
        } else if (stock <= 5) {
          lowCount++;
        }
      } else {
        emptyCount++;
      }
    }

    return Column(
      children: [
        _buildInventorySummaryHeader(10, occupiedCount, lowCount, emptyCount),
        if (occupiedCount == 0)
          const Padding(
            padding: EdgeInsets.only(top: 16),
            child: Text(
                'Assign a medication to a compartment below before creating a schedule.',
                textAlign: TextAlign.center),
          ),
        const SizedBox(height: 16),
        LayoutBuilder(
          builder: (context, constraints) {
            final isWide = constraints.maxWidth >= 720;
            final cards = List.generate(10, (idx) {
              final slotNum = idx + 1;
              final doc = docMap[slotNum];
              return _buildCompartmentSlotCard(
                slotNum,
                doc,
                isDark,
                cardBgColor,
                primaryTextColor,
                secondaryTextColor,
              );
            });

            if (isWide) {
              return Wrap(
                spacing: 16,
                runSpacing: 14,
                children: cards.map((card) {
                  return SizedBox(
                    width: (constraints.maxWidth - 16) / 2,
                    child: card,
                  );
                }).toList(),
              );
            }

            return Column(
              children: cards,
            );
          },
        ),
      ],
    );
  }

  Widget _buildCompartmentSlotCard(
    int slotNum,
    QueryDocumentSnapshot<Map<String, dynamic>>? doc,
    bool isDark,
    Color cardBgColor,
    Color primaryTextColor,
    Color secondaryTextColor,
  ) {
    final data = doc?.data() ?? <String, dynamic>{};
    final medName = (data['medicationName'] as String? ?? '').trim();
    final dosage = data['dosage'] as String? ?? '';
    final stock = data['stockCount'] as int? ?? 0;
    final maxCap = data['maxCapacity'] as int? ?? 20;
    final isAssigned = medName.isNotEmpty;

    final progress = maxCap > 0 ? (stock / maxCap).clamp(0.0, 1.0) : 0.0;
    final isLow = isAssigned && stock <= 5 && stock > 0;
    final isEmpty = isAssigned && stock == 0;
    final lastRefilled = data['lastRefilledAt'] as Timestamp?;
    final refilledStr = lastRefilled != null
        ? DateFormat('MMM d, hh:mm a').format(lastRefilled.toDate())
        : null;

    Color borderColor =
        isDark ? const Color(0xFF374151) : const Color(0xFFE5E7EB);
    Color barColor = const Color(0xFF00A36C);
    if (!isAssigned) {
      borderColor = isDark ? const Color(0xFF262626) : const Color(0xFFE2E8F0);
    } else if (isEmpty) {
      borderColor = const Color(0xFFFCA5A5);
      barColor = const Color(0xFFEF4444);
    } else if (isLow) {
      borderColor = const Color(0xFFFBBF24);
      barColor = const Color(0xFFF59E0B);
    }

    return Container(
      margin: const EdgeInsets.only(bottom: 14),
      padding: const EdgeInsets.all(18),
      decoration: BoxDecoration(
        color: cardBgColor,
        borderRadius: BorderRadius.circular(24),
        border: Border.all(
          color: borderColor,
          width: (isLow || isEmpty) ? 1.5 : 1,
        ),
        boxShadow: [
          BoxShadow(
            color: Colors.black.withValues(alpha: isDark ? 0.2 : 0.03),
            blurRadius: 10,
            offset: const Offset(0, 3),
          ),
        ],
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            crossAxisAlignment: CrossAxisAlignment.center,
            children: [
              Container(
                padding:
                    const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
                decoration: BoxDecoration(
                  color: isAssigned
                      ? const Color(0xFFE6F7F0)
                      : (isDark
                          ? const Color(0xFF1E293B)
                          : const Color(0xFFF1F5F9)),
                  borderRadius: BorderRadius.circular(12),
                ),
                child: Text(
                  'Comp $slotNum',
                  style: TextStyle(
                    fontSize: 13,
                    fontWeight: FontWeight.bold,
                    color: isAssigned
                        ? const Color(0xFF00A36C)
                        : secondaryTextColor,
                  ),
                ),
              ),
              const SizedBox(width: 12),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      isAssigned ? medName : 'Empty / Unassigned',
                      style: TextStyle(
                        fontSize: 16,
                        fontWeight: FontWeight.bold,
                        color:
                            isAssigned ? primaryTextColor : secondaryTextColor,
                      ),
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                    ),
                    const SizedBox(height: 2),
                    Text(
                      isAssigned
                          ? (dosage.isNotEmpty ? dosage : 'Configured slot')
                          : 'No medication assigned',
                      style: TextStyle(fontSize: 12, color: secondaryTextColor),
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                    ),
                  ],
                ),
              ),
              const SizedBox(width: 8),
              if (!isAssigned)
                _inventoryStatusBadge('Empty Slot', Colors.grey,
                    Colors.grey.withValues(alpha: 0.15))
              else if (isEmpty)
                _inventoryStatusBadge(
                    'Empty', const Color(0xFFEF4444), const Color(0xFFFEE2E2))
              else if (isLow)
                _inventoryStatusBadge('Low Stock', const Color(0xFFD97706),
                    const Color(0xFFFEF3C7))
              else
                _inventoryStatusBadge(
                    'Ready', const Color(0xFF10B981), const Color(0xFFD1FAE5)),
            ],
          ),
          const SizedBox(height: 14),

          // Progress indicator for stocked pills
          Row(
            children: [
              Expanded(
                child: ClipRRect(
                  borderRadius: BorderRadius.circular(8),
                  child: LinearProgressIndicator(
                    value: isAssigned ? progress : 0.0,
                    minHeight: 10,
                    backgroundColor: isDark
                        ? const Color(0xFF374151)
                        : const Color(0xFFF3F4F6),
                    valueColor: AlwaysStoppedAnimation<Color>(barColor),
                  ),
                ),
              ),
              const SizedBox(width: 14),
              Text(
                isAssigned ? '$stock / $maxCap pills' : '0 / $maxCap pills',
                style: TextStyle(
                  fontSize: 13,
                  fontWeight: FontWeight.w600,
                  color: primaryTextColor.withValues(alpha: 0.8),
                ),
              ),
            ],
          ),

          const SizedBox(height: 6),
          Text(
            isAssigned && refilledStr != null
                ? 'Last refilled: $refilledStr'
                : (isAssigned
                    ? 'Stock ready for dispensing'
                    : 'Dispenser slot available'),
            style: TextStyle(fontSize: 11, color: secondaryTextColor),
          ),

          // Caregiver Editing Controls (Role-based permissions)
          if (widget.isCaregiver) ...[
            const SizedBox(height: 10),
            Wrap(
              alignment: WrapAlignment.end,
              spacing: 8,
              runSpacing: 8,
              children: [
                OutlinedButton.icon(
                  style: OutlinedButton.styleFrom(
                    foregroundColor: primaryTextColor,
                    side: BorderSide(color: Colors.grey.shade400),
                    shape: RoundedRectangleBorder(
                        borderRadius: BorderRadius.circular(16)),
                    padding:
                        const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
                  ),
                  onPressed: () => _showUpdateMedNameSheet(
                      context, slotNum, data, doc?.reference),
                  icon: const Icon(Icons.edit_outlined, size: 15),
                  label: Text(
                    isAssigned ? 'Edit Medication' : 'Assign Medication',
                    style: const TextStyle(
                        fontWeight: FontWeight.bold, fontSize: 12),
                  ),
                ),
                if (isAssigned) ...[
                  ElevatedButton.icon(
                    style: ElevatedButton.styleFrom(
                      backgroundColor: const Color(0xFF00A36C),
                      shape: RoundedRectangleBorder(
                          borderRadius: BorderRadius.circular(16)),
                      padding: const EdgeInsets.symmetric(
                          horizontal: 14, vertical: 8),
                    ),
                    onPressed: () => _refillCompartment(
                        context, slotNum, data, doc?.reference),
                    icon: const Icon(Icons.refresh_rounded,
                        size: 15, color: Colors.white),
                    label: const Text('Refill',
                        style: TextStyle(
                            fontWeight: FontWeight.bold,
                            fontSize: 12,
                            color: Colors.white)),
                  ),
                ],
              ],
            ),
          ],
        ],
      ),
    );
  }

  Widget _buildInventorySummaryHeader(
      int total, int occupied, int lowCount, int emptyCount) {
    return Container(
      padding: const EdgeInsets.all(18),
      decoration: BoxDecoration(
        gradient: const LinearGradient(
            colors: [Color(0xFF00C882), Color(0xFF00A36C)]),
        borderRadius: BorderRadius.circular(24),
        boxShadow: [
          BoxShadow(
            color: const Color(0xFF00A36C).withValues(alpha: 0.25),
            blurRadius: 12,
            offset: const Offset(0, 4),
          ),
        ],
      ),
      child: Row(
        mainAxisAlignment: MainAxisAlignment.spaceAround,
        children: [
          _inventorySummaryItem(
              '$total', 'Available Comps', Icons.grid_view_rounded),
          _inventorySummaryDivider(),
          _inventorySummaryItem(
              '$occupied', 'Occupied', Icons.check_circle_rounded),
          _inventorySummaryDivider(),
          _inventorySummaryItem(
              '$lowCount', 'Low Stock', Icons.warning_amber_rounded),
          _inventorySummaryDivider(),
          _inventorySummaryItem('$emptyCount', 'Empty Slots',
              Icons.remove_circle_outline_rounded),
        ],
      ),
    );
  }

  Widget _inventorySummaryItem(String value, String label, IconData icon) {
    return Column(
      children: [
        Icon(icon, color: Colors.white70, size: 18),
        const SizedBox(height: 4),
        Text(value,
            style: const TextStyle(
                color: Colors.white,
                fontSize: 18,
                fontWeight: FontWeight.w900)),
        Text(label,
            style: const TextStyle(color: Colors.white70, fontSize: 11)),
      ],
    );
  }

  Widget _inventorySummaryDivider() {
    return Container(width: 1, height: 36, color: Colors.white24);
  }

  Widget _inventoryStatusBadge(String text, Color textColor, Color bgColor) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
      decoration: BoxDecoration(
        color: bgColor,
        borderRadius: BorderRadius.circular(10),
      ),
      child: Text(
        text,
        style: TextStyle(
          fontSize: 11,
          fontWeight: FontWeight.bold,
          color: textColor,
        ),
      ),
    );
  }

  // ─────────────────────────────────────────────────────────────────────────
  // Main Build
  // ─────────────────────────────────────────────────────────────────────────

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final primaryTextColor = theme.colorScheme.onSurface;
    final secondaryTextColor = primaryTextColor.withValues(alpha: 0.65);

    final content = Stack(
      children: [
        SingleChildScrollView(
          physics: const BouncingScrollPhysics(),
          padding: const EdgeInsets.fromLTRB(20, 16, 20, 90),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              if (!widget.isStandalone) ...[
                Row(
                  mainAxisAlignment: MainAxisAlignment.spaceBetween,
                  children: [
                    Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          _selectedSection == 'schedule'
                              ? 'Schedule'
                              : 'Pill Inventory',
                          style: TextStyle(
                            fontSize: 28,
                            fontWeight: FontWeight.w900,
                            color: primaryTextColor,
                            letterSpacing: -0.5,
                          ),
                        ),
                        const SizedBox(height: 4),
                        Text(
                          _selectedSection == 'schedule'
                              ? DateFormat('EEEE, d MMMM yyyy')
                                  .format(_selectedDate)
                              : 'SmartDose 10-Compartment Dispenser',
                          style: TextStyle(
                              fontSize: 15, color: secondaryTextColor),
                        ),
                      ],
                    ),
                    GestureDetector(
                      onTap: () {
                        Navigator.push(
                          context,
                          MaterialPageRoute(
                              builder: (_) => const PatientAlertsTab()),
                        );
                      },
                      child: Container(
                        width: 44,
                        height: 44,
                        decoration: BoxDecoration(
                          color: theme.cardTheme.color ??
                              theme.colorScheme.surface,
                          shape: BoxShape.circle,
                          boxShadow: [
                            BoxShadow(
                              color: Colors.black.withValues(
                                  alpha: theme.brightness == Brightness.dark
                                      ? 0.2
                                      : 0.04),
                              blurRadius: 10,
                            ),
                          ],
                        ),
                        child: Icon(LucideIcons.bell,
                            color: primaryTextColor, size: 20),
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 16),
              ],
              _buildSectionSegmentedControl(),
              const SizedBox(height: 20),
              if (_selectedSection == 'schedule') ...[
                _buildScheduleSafetyNotice(),
                _buildDateStrip(),
                const SizedBox(height: 24),
                _buildScheduleList(),
              ] else ...[
                _buildInventoryContent(),
              ],
            ],
          ),
        ),

        // Floating Action Button (Caregiver only on schedule section)
        if (widget.isCaregiver &&
            _uid != null &&
            _selectedSection == 'schedule')
          Positioned(
            bottom: 20,
            left: 0,
            right: 0,
            child: Center(
              child: GestureDetector(
                onTap: () => _showMedicationSheet(),
                child: Container(
                  padding:
                      const EdgeInsets.symmetric(horizontal: 24, vertical: 14),
                  decoration: BoxDecoration(
                    gradient: const LinearGradient(
                      begin: Alignment.centerLeft,
                      end: Alignment.centerRight,
                      colors: [Color(0xFF00C882), Color(0xFF00A36C)],
                    ),
                    borderRadius: BorderRadius.circular(30),
                    boxShadow: [
                      BoxShadow(
                        color: const Color(0xFF00A36C).withValues(alpha: 0.38),
                        blurRadius: 16,
                        offset: const Offset(0, 6),
                      ),
                    ],
                  ),
                  child: const Row(
                    mainAxisSize: MainAxisSize.min,
                    children: [
                      Icon(Icons.add_rounded, color: Colors.white, size: 22),
                      SizedBox(width: 8),
                      Text(
                        'Schedule medication',
                        style: TextStyle(
                            fontSize: 16,
                            fontWeight: FontWeight.bold,
                            color: Colors.white),
                      ),
                    ],
                  ),
                ),
              ),
            ),
          ),
      ],
    );

    if (widget.isStandalone) {
      return Scaffold(
        backgroundColor: theme.scaffoldBackgroundColor,
        appBar: AppBar(
          title: Text(
            _selectedSection == 'schedule'
                ? 'Medication Schedule'
                : 'Pill Inventory',
            style:
                TextStyle(fontWeight: FontWeight.bold, color: primaryTextColor),
          ),
          backgroundColor: theme.cardTheme.color ?? theme.colorScheme.surface,
          elevation: 0,
          leading: IconButton(
            icon:
                Icon(Icons.arrow_back_ios_new_rounded, color: primaryTextColor),
            onPressed: () => Navigator.pop(context),
          ),
          actions: [
            IconButton(
              icon: Icon(LucideIcons.bell, color: primaryTextColor, size: 20),
              onPressed: () {
                Navigator.push(
                  context,
                  MaterialPageRoute(builder: (_) => const PatientAlertsTab()),
                );
              },
            ),
          ],
        ),
        body: content,
      );
    }

    return content;
  }

  Widget _buildDateStrip() {
    const dayLabels = ['Mo', 'Tu', 'We', 'Th', 'Fr', 'Sa', 'Su'];
    final theme = Theme.of(context);
    final isDark = theme.brightness == Brightness.dark;
    final cardBgColor = theme.cardTheme.color ?? theme.colorScheme.surface;
    final primaryTextColor = theme.colorScheme.onSurface;

    return Row(
      mainAxisAlignment: MainAxisAlignment.spaceBetween,
      children: List.generate(7, (index) {
        final date = _weekDays[index];
        final isSelected = index == _selectedDateIndex;
        final now = _now;
        final isToday = date.day == now.day &&
            date.month == now.month &&
            date.year == now.year;

        return GestureDetector(
          onTap: () => setState(() => _selectedDateIndex = index),
          child: AnimatedContainer(
            duration: const Duration(milliseconds: 200),
            width: 44,
            padding: const EdgeInsets.symmetric(vertical: 12),
            decoration: BoxDecoration(
              color: isSelected
                  ? const Color(0xFF00A36C)
                  : (isToday
                      ? (isDark
                          ? const Color(0xFF064E3B)
                          : const Color(0xFFE6F7F0))
                      : cardBgColor),
              borderRadius: BorderRadius.circular(16),
              boxShadow: isSelected
                  ? [
                      BoxShadow(
                        color: const Color(0xFF00A36C).withValues(alpha: 0.35),
                        blurRadius: 8,
                        offset: const Offset(0, 4),
                      ),
                    ]
                  : [
                      BoxShadow(
                        color:
                            Colors.black.withValues(alpha: isDark ? 0.2 : 0.03),
                        blurRadius: 6,
                        offset: const Offset(0, 2),
                      ),
                    ],
            ),
            child: Column(
              children: [
                Text(
                  dayLabels[index],
                  style: TextStyle(
                    fontSize: 12,
                    fontWeight: FontWeight.w600,
                    color: isSelected
                        ? Colors.white
                        : (isToday
                            ? const Color(0xFF00A36C)
                            : primaryTextColor.withValues(alpha: 0.6)),
                  ),
                ),
                const SizedBox(height: 6),
                Text(
                  '${date.day}',
                  style: TextStyle(
                    fontSize: 16,
                    fontWeight: FontWeight.bold,
                    color: isSelected ? Colors.white : primaryTextColor,
                  ),
                ),
              ],
            ),
          ),
        );
      }),
    );
  }

  List<Widget> _buildScheduleReviewNotices(
      List<QueryDocumentSnapshot<Map<String, dynamic>>> schedules) {
    final notices = <Widget>[];
    if (_inventoryLoadError != null && schedules.any((doc) {
      final data = doc.data();
      return data['patientUid'] == _uid && data['deviceId'] == _linkedDeviceId &&
          data['isActive'] == true;
    })) {
      notices.add(const Card(
        child: Padding(
          padding: EdgeInsets.all(16),
          child: Text('Cannot verify schedules against Pill Inventory. Check your connection and review the inventory.'),
        ),
      ));
    }
    for (final doc in schedules) {
      final data = doc.data();
      if (data['patientUid'] != _uid || data['deviceId'] != _linkedDeviceId ||
          data['isActive'] != true) {
        continue;
      }
      final slot = _scheduleCompartmentNumber(data);
      final inventory = slot == null
          ? null
          : _latestCompartmentDocs
              .where((item) => _compartmentNumber(item) == slot)
              .firstOrNull;
      final inventoryData = inventory?.data();
      final name = data['medicationName'];
      final dosage = data['dosage'];
      final mismatch = _isInventoryLoaded &&
          (slot == null || inventoryData == null || name is! String || name.isEmpty ||
              dosage is! String || dosage.isEmpty ||
              inventoryData['medicationName'] != name || inventoryData['dosage'] != dosage);
      final timestamp = data['scheduledTime'];
      final frequency = data['frequency'];
      final expiredOnce = frequency is String && frequency.toLowerCase() == 'once' &&
          timestamp is Timestamp &&
          DateTime.now().difference(timestamp.toDate()) >= const Duration(minutes: 5);
      if (!mismatch && !expiredOnce) continue;
      final title = slot == null
          ? 'Schedule needs review'
          : 'Schedule for C$slot needs review';
      notices.add(Card(
        child: Padding(
          padding: const EdgeInsets.all(16),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Text(title, style: const TextStyle(fontWeight: FontWeight.bold)),
              if (mismatch) const Text(
                  'The medication or dosage does not match Pill Inventory. Verify the prescription before changing the schedule.'),
              if (expiredOnce) const Text(
                  'This one-time schedule has passed. Verify the intended date and time.'),
              if (widget.isCaregiver)
                Wrap(
                  spacing: 8,
                  children: [
                    TextButton(
                      onPressed: () => _showMedicationSheet(editDoc: doc),
                      child: const Text('Review schedule'),
                    ),
                    if (expiredOnce && !mismatch)
                      TextButton(
                        onPressed: () => _deleteSchedule(doc),
                        child: const Text('Remove expired'),
                      ),
                  ],
                ),
            ],
          ),
        ),
      ));
    }
    return notices;
  }

  Widget _buildScheduleList() {
    final theme = Theme.of(context);
    final cardBgColor = theme.cardTheme.color ?? theme.colorScheme.surface;
    final primaryTextColor = theme.colorScheme.onSurface;
    final secondaryTextColor = primaryTextColor.withValues(alpha: 0.65);

    if (_resolvingDevice) return _buildDataLoading();
    if (_schedulesStream == null) return _buildConnectionNotice();

    return StreamBuilder<QuerySnapshot<Map<String, dynamic>>>(
      stream: _schedulesStream,
      builder: (context, snapshot) {
        if (snapshot.hasError) {
          return _buildDataError(
              'Could not load medication schedules', snapshot.error);
        }
        if (!snapshot.hasData &&
            snapshot.connectionState == ConnectionState.waiting) {
          return const Padding(
            padding: EdgeInsets.symmetric(vertical: 40),
            child: Center(child: SmartDoseLoading(size: 80)),
          );
        }

        final allDocs = snapshot.data?.docs ?? [];
        final reviewNotices = _buildScheduleReviewNotices(allDocs);
        final targetDay = DateTime(
            _selectedDate.year, _selectedDate.month, _selectedDate.day);

        final docs = allDocs.where((doc) {
          final data = doc.data();
          if (data['patientUid'] != _uid ||
              data['deviceId'] != _linkedDeviceId) {
            return false;
          }
          if ((data['isActive'] ?? true) != true) return false;
          final ts = data['scheduledTime'] as Timestamp?;
          if (ts == null) return false;
          final schedDate = ts.toDate();
          final schedDay =
              DateTime(schedDate.year, schedDate.month, schedDate.day);

          if (targetDay.isBefore(schedDay)) return false;

          final freq =
              (data['frequency'] as String? ?? 'Daily').trim().toLowerCase();
          if (freq == 'daily') {
            return true;
          } else if (freq == 'weekly') {
            return targetDay.weekday == schedDay.weekday;
          } else {
            return targetDay.year == schedDay.year &&
                targetDay.month == schedDay.month &&
                targetDay.day == schedDay.day;
          }
        }).toList();

        docs.sort((a, b) {
          final tsA = a.data()['scheduledTime'] as Timestamp?;
          final tsB = b.data()['scheduledTime'] as Timestamp?;
          if (tsA == null || tsB == null) return 0;
          return tsA.compareTo(tsB);
        });

        if (docs.isEmpty) {
          return Column(children: [
          ...reviewNotices,
          Container(
            margin: const EdgeInsets.only(top: 24),
            padding: const EdgeInsets.all(32),
            decoration: BoxDecoration(
              color: cardBgColor,
              borderRadius: BorderRadius.circular(24),
            ),
            child: Column(
              children: [
                Icon(Icons.calendar_today_outlined,
                    size: 48, color: secondaryTextColor.withValues(alpha: 0.4)),
                const SizedBox(height: 16),
                Text(
                  'No medications scheduled',
                  style: TextStyle(
                      fontSize: 18,
                      fontWeight: FontWeight.bold,
                      color: primaryTextColor),
                ),
                const SizedBox(height: 8),
                Text(
                  widget.isCaregiver
                      ? 'Tap "Schedule medication" below to create a schedule from your Pill Inventory.'
                      : 'Your caregiver configures and manages your medication schedules.',
                  textAlign: TextAlign.center,
                  style: TextStyle(fontSize: 14, color: secondaryTextColor),
                ),
              ],
            ),
          )]);
        }

        return Column(
          children: [
            ...reviewNotices,
            ...docs.map((doc) => _buildScheduleCard(doc)),
          ],
        );
      },
    );
  }

  String _resolveScheduleStatus(DocumentSnapshot<Map<String, dynamic>> doc) {
    final med = doc.data() ?? {};
    final ts = med['scheduledTime'] as Timestamp?;
    final date = ts?.toDate();
    if (date == null) {
      return med['status'] as String? ?? 'Upcoming';
    }
    final targetDay =
        DateTime(_selectedDate.year, _selectedDate.month, _selectedDate.day);
    final scheduledOnDay = DateTime(
      targetDay.year,
      targetDay.month,
      targetDay.day,
      date.hour,
      date.minute,
    );
    final medName =
        (med['medicationName'] as String? ?? '').trim().toLowerCase();

    final matchingLogs = _latestLogDocs.where((logDoc) {
      final log = logDoc.data();
      if (log['patientUid'] != _uid || log['deviceId'] != _linkedDeviceId) {
        return false;
      }
      if (log['eventTimeKnown'] == false) return false;
      final logTs = log['timestamp'] as Timestamp?;
      if (logTs == null) return false;
      final logTime = logTs.toDate();
      final sameSchedule = log['scheduleId'] == doc.id ||
          (medName.isNotEmpty &&
              (log['medicationName'] as String? ?? '').trim().toLowerCase() ==
                  medName);
      return sameSchedule &&
          logTime.difference(scheduledOnDay).abs().inMinutes <= 60;
    }).toList();

    for (final logDoc in matchingLogs) {
      final log = logDoc.data();
      if (isRecordedIntake(log)) {
        return doseOutcome(log) == 'late' ? 'Late' : 'Taken';
      }
    }
    for (final logDoc in matchingLogs) {
      if (doseOutcome(logDoc.data()) == 'dispensed') {
        return 'Dispensed';
      }
    }
    for (final logDoc in matchingLogs) {
      final outcome = doseOutcome(logDoc.data());
      if (const [
        'missed',
        'failed',
        'partial',
        'error',
        'out_of_stock',
        'dispense_blocked',
        'compartment_mismatch',
      ].contains(outcome)) {
        return 'Missed';
      }
    }

    if (scheduledOnDay
        .isBefore(_now.subtract(const Duration(minutes: 30)))) {
      return 'Missed';
    }
    return 'Upcoming';
  }

  Widget _buildScheduleCard(DocumentSnapshot<Map<String, dynamic>> doc) {
    final med = doc.data() ?? {};
    final name = med['medicationName'] ?? 'Medication';
    final dosage = med['dosage'] ?? 'Dosage not set';
    final comp = med['compCode'] ?? med['compartment'] ?? 'C1';
    final status = _resolveScheduleStatus(doc);
    final ts = med['scheduledTime'] as Timestamp?;
    final date = ts?.toDate();
    final timeNumStr =
        date != null ? DateFormat('hh:mm').format(date) : '--:--';
    final amPmStr = date != null ? DateFormat('a').format(date) : '';

    final theme = Theme.of(context);
    final isDark = theme.brightness == Brightness.dark;
    final cardBgColor = theme.cardTheme.color ?? theme.colorScheme.surface;
    final primaryTextColor = theme.colorScheme.onSurface;
    final secondaryTextColor = primaryTextColor.withValues(alpha: 0.65);

    Color statusBg;
    Color statusText;
    IconData statusIcon;

    switch (status.toLowerCase()) {
      case 'taken':
        statusBg = isDark ? const Color(0xFF064E3B) : const Color(0xFFD1FAE5);
        statusText = const Color(0xFF10B981);
        statusIcon = Icons.check_circle_outline_rounded;
        break;
      case 'dispensed':
        statusBg = isDark ? const Color(0xFF1E3A8A) : const Color(0xFFDBEAFE);
        statusText = const Color(0xFF3B82F6);
        statusIcon = Icons.sensors_rounded;
        break;
      case 'missed':
        statusBg = isDark ? const Color(0xFF7F1D1D) : const Color(0xFFFEE2E2);
        statusText = const Color(0xFFEF4444);
        statusIcon = Icons.cancel_outlined;
        break;
      case 'late':
        statusBg = isDark ? const Color(0xFF78350F) : const Color(0xFFFEF3C7);
        statusText = const Color(0xFFF59E0B);
        statusIcon = Icons.access_time_rounded;
        break;
      default:
        statusBg = isDark ? const Color(0xFF064E3B) : const Color(0xFFE6F7F0);
        statusText = const Color(0xFF00A36C);
        statusIcon = Icons.access_time_rounded;
    }

    return Dismissible(
      key: Key(doc.id),
      direction: widget.isCaregiver
          ? DismissDirection.endToStart
          : DismissDirection.none,
      background: Container(
        margin: const EdgeInsets.only(bottom: 14),
        alignment: Alignment.centerRight,
        padding: const EdgeInsets.only(right: 24),
        decoration: BoxDecoration(
          color: isDark ? const Color(0xFF7F1D1D) : const Color(0xFFFEE2E2),
          borderRadius: BorderRadius.circular(24),
        ),
        child: const Icon(Icons.delete_outline_rounded,
            color: Color(0xFFEF4444), size: 28),
      ),
      confirmDismiss: (_) async {
        if (!widget.isCaregiver) return false;
        final confirmed = await showDialog<bool>(
              context: context,
              builder: (ctx) => AlertDialog(
                title: const Text('Remove medication?'),
                content: Text('Remove $name from this schedule?'),
                actions: [
                  TextButton(
                      onPressed: () => Navigator.pop(ctx, false),
                      child: const Text('Cancel')),
                  TextButton(
                    onPressed: () => Navigator.pop(ctx, true),
                    child: const Text('Remove',
                        style: TextStyle(color: Color(0xFFEF4444))),
                  ),
                ],
              ),
            ) ??
            false;
        return confirmed && await _deleteSchedule(doc);
      },
      child: GestureDetector(
        onTap: () => widget.isCaregiver
            ? _showMedicationSheet(editDoc: doc)
            : _showReadOnlyMedicationDetails(doc),
        child: Container(
          margin: const EdgeInsets.only(bottom: 14),
          padding: const EdgeInsets.all(18),
          decoration: BoxDecoration(
            color: cardBgColor,
            borderRadius: BorderRadius.circular(24),
            boxShadow: [
              BoxShadow(
                  color: Colors.black.withValues(alpha: isDark ? 0.2 : 0.03),
                  blurRadius: 12,
                  offset: const Offset(0, 4))
            ],
          ),
          child: Row(
            children: [
              Container(
                width: 60,
                height: 60,
                decoration: BoxDecoration(
                  color: isDark
                      ? const Color(0xFF064E3B).withValues(alpha: 0.5)
                      : const Color(0xFFE6F7F0),
                  shape: BoxShape.circle,
                  border: Border.all(
                    color: const Color(0xFF00A36C).withValues(alpha: 0.3),
                    width: 1.5,
                  ),
                ),
                child: Column(
                  mainAxisAlignment: MainAxisAlignment.center,
                  children: [
                    Text(
                      timeNumStr,
                      style: const TextStyle(
                        fontSize: 14,
                        fontWeight: FontWeight.bold,
                        color: Color(0xFF00A36C),
                      ),
                    ),
                    Text(
                      amPmStr,
                      style: const TextStyle(
                        fontSize: 10,
                        fontWeight: FontWeight.w600,
                        color: Color(0xFF00A36C),
                      ),
                    ),
                  ],
                ),
              ),
              const SizedBox(width: 16),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      name,
                      style: TextStyle(
                        fontSize: 17,
                        fontWeight: FontWeight.bold,
                        color: primaryTextColor,
                      ),
                    ),
                    const SizedBox(height: 4),
                    Text(
                      '$dosage · $comp',
                      style: TextStyle(
                        fontSize: 13,
                        color: secondaryTextColor,
                      ),
                    ),
                  ],
                ),
              ),
              Container(
                padding:
                    const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
                decoration: BoxDecoration(
                  color: statusBg,
                  borderRadius: BorderRadius.circular(12),
                ),
                child: Row(
                  children: [
                    Icon(statusIcon, color: statusText, size: 14),
                    const SizedBox(width: 4),
                    Text(
                      status,
                      style: TextStyle(
                        fontSize: 12,
                        fontWeight: FontWeight.bold,
                        color: statusText,
                      ),
                    ),
                  ],
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
