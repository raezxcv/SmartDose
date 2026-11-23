import 'dart:convert';

import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:firebase_auth/firebase_auth.dart';
import 'package:http/http.dart' as http;
import 'package:uuid/uuid.dart';

typedef DeviceReader = Future<Map<String, dynamic>?> Function(String deviceId);
typedef HardwareTokenProvider = Future<String?> Function(bool forceRefresh);

class HardwareCommandException implements Exception {
  final String message;
  final String? commandId;
  final bool outcomeUnknown;

  const HardwareCommandException(
    this.message, {
    this.commandId,
    this.outcomeUnknown = false,
  });

  @override
  String toString() => message;
}

class HardwareCommandResult {
  final String id;
  final Map<String, dynamic> data;

  const HardwareCommandResult(this.id, this.data);
}

/// Sends each command once, then waits for the ESP32 to acknowledge its outcome.
class HardwareService {
  static bool supportsEmergencySlot(Object? version) {
    return _supportsVersion(version, 3, 4, 7);
  }

  static bool supportsScheduleResume(Object? version) {
    return _supportsVersion(version, 3, 4, 29);
  }

  static bool _supportsVersion(
      Object? version, int major, int minor, int patch) {
    if (version is! String) return false;
    final match = RegExp(r'^v?(\d{1,3})\.(\d{1,3})\.(\d{1,3})$')
        .firstMatch(version.trim());
    if (match == null) return false;
    final parts = [for (var i = 1; i <= 3; i++) int.parse(match.group(i)!)];
    return parts[0] > major ||
        (parts[0] == major &&
            (parts[1] > minor || (parts[1] == minor && parts[2] >= patch)));
  }

  static final HardwareService instance = HardwareService();
  static const heartbeatMaxAge = Duration(seconds: 90);
  static const commandMaxAge = Duration(seconds: 120);
  static const acknowledgementTimeout = Duration(seconds: 110);

  final http.Client _client;
  final DeviceReader _readDevice;
  final HardwareTokenProvider _getIdToken;
  final DateTime Function() _now;
  final Future<void> Function(Duration) _delay;
  final String Function() _newId;
  final Duration _pollInterval;
  final Duration _acknowledgementTimeout;
  final Duration _requestTimeout;
  final Set<String> _activeDevices = {};
  final String _databaseUrl;

  HardwareService({
    http.Client? client,
    DeviceReader? readDevice,
    HardwareTokenProvider? getIdToken,
    DateTime Function()? now,
    Future<void> Function(Duration)? delay,
    String Function()? newId,
    Duration pollInterval = const Duration(seconds: 2),
    Duration acknowledgementWait = acknowledgementTimeout,
    Duration requestTimeout = const Duration(seconds: 8),
    String databaseUrl =
        'https://smart-pill-dispenser-baa02-default-rtdb.firebaseio.com',
  })  : _client = client ?? http.Client(),
        _readDevice = readDevice ??
            ((id) async => (await FirebaseFirestore.instance
                    .collection('devices')
                    .doc(id)
                    .get(const GetOptions(source: Source.server)))
                .data()),
        _getIdToken = getIdToken ??
            ((forceRefresh) async =>
                FirebaseAuth.instance.currentUser?.getIdToken(forceRefresh)),
        _now = now ?? DateTime.now,
        _delay = delay ?? ((duration) => Future<void>.delayed(duration)),
        _newId = newId ?? (() => const Uuid().v4()),
        _pollInterval = pollInterval,
        _acknowledgementTimeout = acknowledgementWait,
        _requestTimeout = requestTimeout,
        _databaseUrl = databaseUrl;

  static bool isDeviceOnline(Map<String, dynamic>? device, {DateTime? now}) {
    if (device?['isOnline'] != true) return false;
    final heartbeat = device?['lastHeartbeat'];
    if (heartbeat is! Timestamp) return false;
    final age = (now ?? DateTime.now()).difference(heartbeat.toDate());
    return !age.isNegative && age < heartbeatMaxAge;
  }

  Uri _commandsUri(String deviceId, [String? commandId]) {
    final suffix = commandId == null ? '' : '/$commandId';
    final uri =
        Uri.parse('$_databaseUrl/hardware/$deviceId/commands$suffix.json');
    if (commandId != null) return uri;
    // The status index returns only unfinished commands. Terminal history can
    // grow indefinitely, but must not slow every new hardware request.
    return uri.replace(queryParameters: {
      'orderBy': jsonEncode('status'),
      'startAt': jsonEncode('pending'),
      'endAt': jsonEncode('processing'),
    });
  }

  Future<Map<String, dynamic>?> _get(Uri uri) async {
    final response = await _authorizedRequest(uri);
    if (response.statusCode < 200 || response.statusCode >= 300) {
      throw HardwareCommandException(
        response.statusCode == 401 || response.statusCode == 403
            ? 'Dispenser access is not available. Sign in again and check that the patient has approved your caregiver connection.'
            : 'Could not read dispenser commands (HTTP ${response.statusCode}).',
      );
    }
    final decoded = jsonDecode(response.body);
    if (decoded == null) return null;
    if (decoded is! Map) {
      throw const HardwareCommandException('Invalid dispenser response.');
    }
    return Map<String, dynamic>.from(decoded);
  }

  Future<http.Response> _authorizedRequest(
    Uri uri, {
    String? body,
    void Function()? onDispatch,
    void Function()? onUnauthorized,
  }) async {
    for (int attempt = 0; attempt < 2; attempt++) {
      String? token;
      try {
        token = await _getIdToken(attempt > 0).timeout(_requestTimeout);
      } catch (_) {
        throw const HardwareCommandException(
          'Could not authenticate the dispenser request. Sign in again and check your internet connection.',
        );
      }
      if (token == null || token.trim().isEmpty) {
        throw const HardwareCommandException(
          'Sign in before sending a dispenser command.',
        );
      }
      final authenticatedUri = uri.replace(queryParameters: {
        ...uri.queryParameters,
        'auth': token,
      });
      onDispatch?.call();
      final response = await (body == null
              ? _client.get(authenticatedUri)
              : _client.put(authenticatedUri,
                  headers: {'Content-Type': 'application/json'}, body: body))
          .timeout(_requestTimeout);
      if (response.statusCode != 401 || attempt > 0) return response;
      // Explicit rejection proves this write did not execute. Only then may
      // the same request be retried once with a freshly authenticated token.
      onUnauthorized?.call();
    }
    throw const HardwareCommandException('Dispenser authentication failed.');
  }

  Future<HardwareCommandResult> sendCommand({
    required String deviceId,
    required String expectedPatientUid,
    required String type,
    int? slot,
    int? quantity,
    Future<void> Function(String commandId)? beforeSend,
  }) async {
    final id = deviceId.trim().toUpperCase();
    if (!RegExp(r'^[A-Z0-9_-]+$').hasMatch(id)) {
      throw const HardwareCommandException(
        'Connect a SmartDose dispenser first.',
      );
    }
    if (!{'emergency', 'dispense', 'sync', 'restart', 'resume_schedules'}
        .contains(type)) {
      throw const HardwareCommandException('Unsupported dispenser command.');
    }
    if (type == 'dispense' &&
        (slot == null ||
            slot < 1 ||
            slot > 10 ||
            quantity == null ||
            quantity < 1 ||
            quantity > 5)) {
      throw const HardwareCommandException(
        'Choose a slot from 1 to 10 and quantity from 1 to 5.',
      );
    }
    if (type == 'emergency' &&
        slot != null &&
        (slot < 1 || slot > 10 || quantity != 1)) {
      throw const HardwareCommandException(
          'Choose a compartment for one pill.');
    }
    if (!_activeDevices.add(id)) {
      throw const HardwareCommandException(
        'Wait for the current dispenser command to finish.',
      );
    }

    String? commandId;
    bool deliveryAttempted = false;
    try {
      Map<String, dynamic>? device;
      try {
        device = await _readDevice(id).timeout(_requestTimeout);
      } on FirebaseException catch (error) {
        if (error.code == 'permission-denied' ||
            error.code == 'unauthenticated') {
          throw const HardwareCommandException(
            'Dispenser access is not available. Sign in again and check that the patient has approved your caregiver connection.',
          );
        }
        rethrow;
      }
      if (!isDeviceOnline(device, now: _now())) {
        throw const HardwareCommandException(
          'The dispenser is offline or its heartbeat is stale. Check its power and Wi-Fi.',
        );
      }
      if (expectedPatientUid.isEmpty ||
          device?['patientUid'] != expectedPatientUid) {
        throw const HardwareCommandException(
          'The dispenser account link changed. Refresh the patient and device connection before trying again.',
        );
      }
      // Older firmware cannot refresh standby fields left by a later version.
      // Apply the wake check only to firmware that actually supports it.
      // The ESP still has to enforce its own current state at execution time.
      final firmwareVersion = device?['firmwareVersion'];
      final versionKnown = firmwareVersion is String &&
          RegExp(r'^v?\d{1,3}\.\d{1,3}\.\d{1,3}$')
              .hasMatch(firmwareVersion.trim());
      final standbySupported =
          _supportsVersion(firmwareVersion, 3, 4, 38) ||
              (!versionKnown && device?['standbyEspCapable'] == true);
      if ((type == 'emergency' || type == 'dispense') && standbySupported) {
        final seen = device?['standbyEspLastSeen'];
        final age = seen is Timestamp ? _now().difference(seen.toDate()) : null;
        final requestId = device?['standbyRequestId'];
        final awakeConfirmed = device?['standbyEspCapable'] == true &&
            device?['standbyEspStateKnown'] == true &&
            device?['standbyRequested'] == false &&
            device?['standbyEspActive'] == false &&
            requestId is String &&
            requestId.isNotEmpty &&
            device?['standbyEspRequestId'] == requestId &&
            age != null &&
            !age.isNegative &&
            age < heartbeatMaxAge;
        if (!awakeConfirmed) {
          throw const HardwareCommandException(
            'The dispenser is in standby or has not confirmed it is ready. Check the dispenser and contact support before trying again.',
          );
        }
      }
      if (type == 'emergency' &&
          slot != null &&
          !supportsEmergencySlot(device?['firmwareVersion'])) {
        throw const HardwareCommandException(
          'Update the dispenser firmware to v3.4.7 or newer before selecting an emergency compartment.',
        );
      }
      if (type == 'resume_schedules' &&
          !supportsScheduleResume(device?['firmwareVersion'])) {
        throw const HardwareCommandException(
          'Update the dispenser firmware to v3.4.29 or newer before resuming schedules.',
        );
      }
      final commands = await _get(_commandsUri(id));
      for (final value in (commands ?? {}).values) {
        if (value is! Map) continue;
        final status = value['status'];
        final requestedAt = value['requestedAt'];
        final pendingIsCurrent = requestedAt is! num ||
            _now().millisecondsSinceEpoch - requestedAt <
                commandMaxAge.inMilliseconds;
        if (status == 'processing' ||
            (status == 'pending' && pendingIsCurrent)) {
          throw const HardwareCommandException(
            'The dispenser has an unfinished command. Check its status before sending another.',
          );
        }
      }

      // The existing RTDB schema permits slot-bearing dispense commands.
      // Prefix selected emergency IDs so v3.4.7 records them as emergency.
      final selectedEmergency = type == 'emergency' && slot != null;
      commandId = selectedEmergency ? 'emergency_${_newId()}' : _newId();
      final command = <String, dynamic>{
        'id': commandId,
        'type': selectedEmergency ? 'dispense' : type,
        'patientUid': expectedPatientUid,
        if (slot != null) 'slot': slot,
        if (quantity != null) 'quantity': quantity,
        'requestedAt': {'.sv': 'timestamp'},
        'status': 'pending',
      };
      if (beforeSend != null) {
        await beforeSend(commandId).timeout(_requestTimeout);
      }
      final response = await _authorizedRequest(
        _commandsUri(id, commandId),
        body: jsonEncode(command),
        onDispatch: () => deliveryAttempted = true,
        onUnauthorized: () => deliveryAttempted = false,
      );
      if (response.statusCode < 200 || response.statusCode >= 300) {
        throw HardwareCommandException(
          response.statusCode >= 500
              ? 'Command outcome unknown; check history and the dispenser before trying again.'
              : response.statusCode == 401 || response.statusCode == 403
                  ? 'Dispenser access was denied. Sign in again and check that the patient has approved your caregiver connection.'
                  : 'Command delivery failed (HTTP ${response.statusCode}).',
          commandId: commandId,
          outcomeUnknown: response.statusCode >= 500,
        );
      }

      final deadline = _now().add(_acknowledgementTimeout);
      while (_now().isBefore(deadline)) {
        // A fast command may already be complete when its PUT returns. Read it
        // immediately; only wait between later acknowledgement checks.
        final result = await _get(_commandsUri(id, commandId));
        if (result != null && result['id'] != commandId) {
          throw const HardwareCommandException(
            'Invalid command acknowledgement.',
          );
        }
        final status = result?['status'];
        if (status == 'completed') {
          return HardwareCommandResult(commandId, result!);
        }
        if (status == 'failed' || status == 'rejected') {
          throw HardwareCommandException(
            result?['error']?.toString() ??
                'The dispenser could not complete the command.',
            commandId: commandId,
          );
        }
        await _delay(_pollInterval);
      }
      throw HardwareCommandException(
        'Command outcome unknown; check history and the dispenser before trying again.',
        commandId: commandId,
        outcomeUnknown: true,
      );
    } on HardwareCommandException catch (error) {
      // A final hardware result or an explicit delivery rejection is definitive.
      if (error.commandId != null || !deliveryAttempted) rethrow;
      throw HardwareCommandException(
        'Command outcome unknown; check history and the dispenser before trying again.',
        commandId: commandId,
        outcomeUnknown: true,
      );
    } catch (_) {
      if (deliveryAttempted) {
        throw HardwareCommandException(
          'Command outcome unknown; check history and the dispenser before trying again.',
          commandId: commandId,
          outcomeUnknown: true,
        );
      }
      throw const HardwareCommandException(
        'Could not connect to the dispenser service. Check your internet connection.',
      );
    } finally {
      _activeDevices.remove(id);
    }
  }
}
