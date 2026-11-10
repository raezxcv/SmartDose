import 'dart:async';

import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:flutter/material.dart';
import 'package:uuid/uuid.dart';
import '../../../services/initial_data_stream.dart';

typedef StandbyDeviceReader = Future<String?> Function(String patientUid);
typedef StandbyDeviceWatcher = Stream<Map<String, dynamic>?> Function(
    String id);
typedef StandbyRequest = Future<void> Function(
    String deviceId, String patientUid, bool requested, String requestId);

/// The two acknowledgements refer to the same request, not merely to an old
/// desired value. A stale participant or an unknown state is never confirmed.
class StandbyView {
  final bool ready;
  final bool canWake;
  final bool? confirmed;
  final bool? requested;
  final String? requestId;
  final bool espKnown;
  final bool espAck;
  final bool cameraAck;
  final String message;

  const StandbyView(
      {required this.ready,
      required this.canWake,
      required this.confirmed,
      required this.requested,
      required this.requestId,
      required this.espKnown,
      required this.espAck,
      required this.cameraAck,
      required this.message});

  static bool _fresh(Object? value, DateTime now) {
    if (value is! Timestamp) return false;
    final age = now.difference(value.toDate());
    return !age.isNegative && age < const Duration(seconds: 90);
  }

  static bool supportsFirmware(Object? version) {
    if (version is! String) return false;
    final match = RegExp(r'^v?(\d{1,3})\.(\d{1,3})\.(\d{1,3})$')
        .firstMatch(version.trim());
    if (match == null) return false;
    final major = int.parse(match.group(1)!);
    final minor = int.parse(match.group(2)!);
    final patch = int.parse(match.group(3)!);
    return major > 3 ||
        (major == 3 && (minor > 4 || (minor == 4 && patch >= 38)));
  }

  /// Whether the ESP's standby report itself is current. A normal heartbeat
  /// alone cannot refresh standby fields left behind by older firmware.
  static bool espReportFresh(Map<String, dynamic>? data, DateTime now) {
    return supportsFirmware(data?['firmwareVersion']) &&
        data?['isOnline'] == true &&
        data?['standbyEspCapable'] == true &&
        _fresh(data?['lastHeartbeat'], now) &&
        _fresh(data?['standbyEspLastSeen'], now);
  }

  factory StandbyView.fromDevice(Map<String, dynamic>? data, DateTime now) {
    final requested = data?['standbyRequested'];
    final rawId = data?['standbyRequestId'];
    final id = rawId is String && rawId.isNotEmpty ? rawId : null;
    final espKnown = data?['standbyEspStateKnown'] == true;
    final firmwareSupported = supportsFirmware(data?['firmwareVersion']);
    // A wake request is safe to queue when either participant supports it,
    // or an existing standby request needs recovery. It remains unconfirmed
    // until both freshly acknowledge the new request ID.
    final canWake = (firmwareSupported && data?['standbyEspCapable'] == true) ||
        data?['standbyCameraCapable'] == true ||
        (requested == true && id != null);
    final ready = espReportFresh(data, now) &&
        data?['standbyCameraCapable'] == true &&
        _fresh(data?['standbyCameraLastSeen'], now) &&
        data?['status'] != 'dispensing';
    if (!ready) {
      return StandbyView(
          ready: false,
          canWake: canWake,
          confirmed: null,
          requested: requested is bool ? requested : null,
          requestId: id,
          espKnown: espKnown,
          espAck: false,
          cameraAck: false,
          message: !firmwareSupported
              ? 'Update the dispenser firmware before using Sleep Mode.'
              : canWake
                  ? 'Status unavailable: check both devices and their connection.'
                  : 'Sleep mode unavailable; check both device updates.');
    }
    if (!espKnown) {
      return StandbyView(
          ready: true,
          canWake: canWake,
          confirmed: null,
          requested: requested is bool ? requested : null,
          requestId: id,
          espKnown: false,
          espAck: false,
          cameraAck: false,
          message:
              'Dispenser status unknown. Initialize before using standby.');
    }
    // A freshly upgraded camera may have advertised capability but not yet
    // acknowledged a request. Its ordinary live camera heartbeat is required
    // before treating the initial, never-requested state as awake.
    if (requested == null &&
        id == null &&
        data?['standbyEspActive'] == false &&
        data?['cameraOnline'] == true &&
        _fresh(data?['cameraLastSeen'], now)) {
      return const StandbyView(
          ready: true,
          canWake: true,
          confirmed: false,
          requested: null,
          requestId: null,
          espKnown: true,
          espAck: false,
          cameraAck: false,
          message: 'No standby request yet.');
    }
    final valid = requested is bool && id != null;
    final espAck = valid &&
        data?['standbyEspRequestId'] == id &&
        data?['standbyEspActive'] == requested;
    final cameraAck = valid &&
        data?['standbyCameraRequestId'] == id &&
        data?['standbyCameraActive'] == requested;
    final confirmed = espAck && cameraAck ? requested : null;
    return StandbyView(
        ready: true,
        canWake: canWake,
        confirmed: confirmed,
        requested: requested is bool ? requested : null,
        requestId: id,
        espKnown: true,
        espAck: espAck,
        cameraAck: cameraAck,
        message: confirmed == null
            ? 'Waiting for both devices to confirm.'
            : confirmed
                ? 'Standby on · last confirmed'
                : 'Standby off · last confirmed');
  }
}

class StandbyControl extends StatefulWidget {
  final String? patientUid;
  final FirebaseFirestore? firestore;
  final StandbyDeviceReader? readDeviceId;
  final StandbyDeviceWatcher? watchDevice;
  final StandbyRequest? requestStandby;
  final DateTime Function()? now;
  final String Function()? newRequestId;

  const StandbyControl(
      {super.key,
      required this.patientUid,
      this.firestore,
      this.readDeviceId,
      this.watchDevice,
      this.requestStandby,
      this.now,
      this.newRequestId});

  @override
  State<StandbyControl> createState() => _StandbyControlState();
}

class _StandbyControlState extends State<StandbyControl> {
  FirebaseFirestore get _db => widget.firestore ?? FirebaseFirestore.instance;
  DateTime get _now => widget.now?.call() ?? DateTime.now();
  Future<String?>? _deviceFuture;
  Stream<Map<String, dynamic>?>? _deviceStream;
  String? _streamId;
  String? _pendingId;
  bool? _pendingRequested;
  DateTime? _pendingAt;
  String? _observedId;
  DateTime? _observedAt;
  bool _sending = false;
  Timer? _timer;

  @override
  void initState() {
    super.initState();
    _load();
    _timer = Timer.periodic(const Duration(seconds: 5), (_) {
      if (mounted) setState(() {});
    });
  }

  @override
  void didUpdateWidget(covariant StandbyControl oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.patientUid != widget.patientUid) _load();
  }

  void _load() {
    final uid = widget.patientUid;
    _streamId = null;
    _deviceStream = null;
    _pendingId = null;
    _pendingRequested = null;
    _pendingAt = null;
    _observedId = null;
    _observedAt = null;
    _deviceFuture = uid == null || uid.isEmpty
        ? null
        : (widget.readDeviceId?.call(uid) ??
                _db
                    .collection('users')
                    .doc(uid)
                    .get(const GetOptions(source: Source.server))
                    .then((doc) => doc.data()?['deviceId'] as String?))
            .timeout(const Duration(seconds: 12));
  }

  Stream<Map<String, dynamic>?> _stream(String deviceId) {
    if (_streamId != deviceId) {
      _streamId = deviceId;
      final source = widget.watchDevice?.call(deviceId) ??
          _db
              .collection('devices')
              .doc(deviceId)
              .snapshots()
              .map((doc) => doc.data());
      _deviceStream = withInitialDataDeadline(source);
    }
    return _deviceStream!;
  }

  Future<void> _defaultRequest(
      String id, String patient, bool requested, String requestId) async {
    await _db.runTransaction((transaction) async {
      final patientRef = _db.collection('users').doc(patient);
      final deviceRef = _db.collection('devices').doc(id);
      final patientDoc = await transaction.get(patientRef);
      final deviceDoc = await transaction.get(deviceRef);
      final device = deviceDoc.data();
      if (patientDoc.data()?['deviceId'] != id ||
          device?['patientUid'] != patient) {
        throw StateError('The patient and dispenser link changed.');
      }
      final view = StandbyView.fromDevice(device, _now);
      // A wake request may initialize an explicitly unknown ESP state. It
      // cannot clear an unrelated safety pause; firmware enforces that too.
      if (!view.canWake ||
          (requested && (!view.ready || view.confirmed != false))) {
        throw StateError('The device state changed; check it again.');
      }
      transaction.update(deviceRef, {
        'standbyRequested': requested,
        'standbyRequestId': requestId,
      });
    }).timeout(const Duration(seconds: 12));
  }

  Future<void> _request(String deviceId, bool requested,
      {bool initialize = false}) async {
    final patient = widget.patientUid;
    if (_sending || patient == null) return;
    final accepted = await showDialog<bool>(
        context: context,
        builder: (ctx) => AlertDialog(
              title:
                  Text(requested ? 'Turn on standby?' : 'Wake the dispenser?'),
              content: SingleChildScrollView(
                  child: Text(requested
                      ? 'Scheduled dispensing stops while standby is on. Physical dispensing, refill and app emergency dispensing are unavailable; wake the dispenser before an emergency dispense. Doses missed during standby are not replayed. The physical SOS button remains available.'
                      : 'Doses missed during standby or due while waking are not replayed. Waking does not clear a separate safety pause. App commands, including emergency dispense, may be unavailable until the next minute. The physical SOS button remains available. The ESP32 and camera may return separately. The dispenser may resume before the camera reconnects. The app waits for both devices to confirm. If a device is offline, the request can only take effect after it reconnects.')),
              actions: [
                TextButton(
                    onPressed: () => Navigator.pop(ctx, false),
                    child: const Text('Cancel')),
                FilledButton(
                    onPressed: () => Navigator.pop(ctx, true),
                    child: Text(requested
                        ? 'Turn on standby'
                        : initialize
                            ? 'Initialize'
                            : 'Wake')),
              ],
            ));
    if (accepted != true || !mounted || widget.patientUid != patient) return;
    final requestId = widget.newRequestId?.call() ?? const Uuid().v4();
    setState(() {
      _sending = true;
      _pendingId = requestId;
      _pendingRequested = requested;
      _pendingAt = _now;
    });
    try {
      await (widget.requestStandby ?? _defaultRequest)(
          deviceId, patient, requested, requestId);
    } on FirebaseException catch (error) {
      final denied =
          error.code == 'permission-denied' || error.code == 'unauthenticated';
      if (mounted) {
        if (denied) {
          setState(() {
            _pendingId = null;
            _pendingRequested = null;
            _pendingAt = null;
          });
        }
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(
            content: Text(denied
                ? 'Request denied. Check the patient and caregiver connection.'
                : 'Request not confirmed. Check device status before trying again.')));
      }
    } on StateError {
      if (mounted) {
        setState(() {
          _pendingId = null;
          _pendingRequested = null;
          _pendingAt = null;
        });
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
            content: Text(
                'The device state or patient link changed. Check it again.')));
      }
    } catch (_) {
      if (mounted) {
        // A transaction timeout can be ambiguous. Do not falsely report that
        // neither device received the request, and never retry automatically.
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
            content: Text(
                'Request not confirmed. Check device status before trying again.')));
      }
    } finally {
      if (mounted) setState(() => _sending = false);
    }
  }

  @override
  void dispose() {
    _timer?.cancel();
    super.dispose();
  }

  Widget _tile(
      {required String message,
      required bool? value,
      ValueChanged<bool>? onChanged,
      Widget? action}) {
    return Column(children: [
      Padding(
          padding: const EdgeInsets.symmetric(horizontal: 18, vertical: 10),
          child: Row(children: [
            Container(
                width: 42,
                height: 42,
                decoration: BoxDecoration(
                    color: Theme.of(context).brightness == Brightness.dark
                        ? const Color(0xFF064E3B)
                        : const Color(0xFFE6F7F0),
                    shape: BoxShape.circle),
                child: const Icon(Icons.bedtime_outlined,
                    color: Color(0xFF00A36C), size: 22)),
            const SizedBox(width: 14),
            Expanded(
                child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                  const Text('Sleep Mode',
                      style:
                          TextStyle(fontSize: 16, fontWeight: FontWeight.bold)),
                  const SizedBox(height: 2),
                  Text(message,
                      style: TextStyle(
                          fontSize: 13,
                          color: Theme.of(context)
                              .colorScheme
                              .onSurface
                              .withValues(alpha: 0.65))),
                  if (action != null) action,
                ])),
            if (value == null)
              const Tooltip(
                  message: 'Sleep mode status unknown',
                  child: Padding(
                      padding: EdgeInsets.symmetric(horizontal: 12),
                      child: Icon(Icons.help_outline)))
            else
              Switch.adaptive(
                  value: value,
                  activeTrackColor: const Color(0xFF00A36C),
                  onChanged: onChanged),
          ])),
      Divider(
          height: 1,
          indent: 74,
          endIndent: 18,
          color: Theme.of(context).dividerColor),
    ]);
  }

  @override
  Widget build(BuildContext context) {
    if (_deviceFuture == null) {
      return _tile(
          message: 'Connect a patient and dispenser first.', value: null);
    }
    return FutureBuilder<String?>(
        future: _deviceFuture,
        builder: (context, result) {
          if (result.connectionState != ConnectionState.done) {
            return _tile(message: 'Checking dispenser status…', value: null);
          }
          if (result.hasError) {
            return _tile(
                message: 'Could not load dispenser status.',
                value: null,
                action: TextButton(
                    onPressed: () => setState(_load),
                    child: const Text('Retry')));
          }
          final id = result.data?.trim();
          if (id == null || id.isEmpty) {
            return _tile(message: 'Connect a dispenser first.', value: null);
          }
          return StreamBuilder<Map<String, dynamic>?>(
              stream: _stream(id),
              builder: (context, snapshot) {
                if (snapshot.hasError) {
                  return _tile(
                      message: 'Could not check device status.',
                      value: null,
                      action: TextButton(
                          onPressed: () => setState(_load),
                          child: const Text('Retry')));
                }
                final data = snapshot.data;
                if (data == null) {
                  return _tile(
                      message:
                          snapshot.connectionState == ConnectionState.waiting
                              ? 'Checking dispenser status…'
                              : 'Dispenser record not found.',
                      value: null);
                }
                if (data['patientUid'] != widget.patientUid) {
                  return _tile(
                      message: 'Device link changed. Refresh the connection.',
                      value: null);
                }
                final view = StandbyView.fromDevice(data, _now);
                if (view.requestId != _observedId) {
                  _observedId = view.requestId;
                  _observedAt = _now;
                }
                if (_pendingId != null &&
                    view.requestId == _pendingId &&
                    view.confirmed != null) {
                  _pendingId = null;
                  _pendingRequested = null;
                  _pendingAt = null;
                }
                final awaiting = _pendingId != null ||
                    (view.espKnown &&
                        view.requestId != null &&
                        view.confirmed == null);
                final since = _pendingId != null ? _pendingAt : _observedAt;
                final expired = awaiting &&
                    since != null &&
                    _now.difference(since) >= const Duration(seconds: 120);
                final wakeRequested = _pendingId != null
                    ? _pendingRequested == false
                    : view.requested == false;
                final currentRequestObserved =
                    _pendingId == null || view.requestId == _pendingId;
                final message = awaiting
                    ? expired
                        ? 'Status not confirmed. Check both devices before trying again.'
                        : !view.ready && _pendingId == null
                            ? view.message
                            : currentRequestObserved &&
                                    view.espAck &&
                                    !view.cameraAck
                                ? 'ESP32 confirmed; waiting for Pi.'
                                : currentRequestObserved &&
                                        view.cameraAck &&
                                        !view.espAck
                                    ? 'Pi confirmed; waiting for ESP32.'
                                    : wakeRequested
                                        ? 'Wake requested; devices may return separately. Waiting for both.'
                                        : 'Waiting for both devices to confirm.'
                    : view.message;
                final mayInitialize = view.canWake &&
                    !_sending &&
                    ((view.confirmed == null &&
                            (_pendingId == null || expired)) ||
                        (!view.ready && _pendingId == null));
                final allowSwitch = view.ready &&
                    view.confirmed != null &&
                    !awaiting &&
                    !_sending;
                return _tile(
                    message: message,
                    value: awaiting ? null : view.confirmed,
                    onChanged:
                        allowSwitch ? (value) => _request(id, value) : null,
                    action: mayInitialize
                        ? TextButton(
                            onPressed: () =>
                                _request(id, false, initialize: true),
                            child: const Text('Wake / initialize'))
                        : null);
              });
        });
  }
}
