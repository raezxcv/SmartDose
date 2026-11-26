import 'dart:async';
import 'dart:convert';
import 'dart:math';
import 'package:flutter/foundation.dart';
import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:uuid/uuid.dart';
import 'package:smartdose/services/hardware_service.dart';
import 'package:smartdose/services/compartment_paths.dart';
import 'package:smartdose/services/caregiver_access_service.dart';
import 'package:smartdose/services/device_provisioning_service.dart';

typedef PairingAccessUpdate = Future<void> Function({
  required String patientUid,
  required String caregiverUid,
});

class PairingTokenModel {
  final String tokenId;
  final String patientUid;
  final String patientName;
  final String patientEmail;
  final String pairingCode;
  final DateTime expiresAt;
  final String qrPayload;

  PairingTokenModel({
    required this.tokenId,
    required this.patientUid,
    required this.patientName,
    required this.patientEmail,
    required this.pairingCode,
    required this.expiresAt,
    required this.qrPayload,
  });
}

class PairingService {
  static final Map<String, Future<void>> _patientOperations = {};
  static final Expando<Map<String, Future<void>>> _pendingRequests = Expando();
  final FirebaseFirestore? _customDb;
  FirebaseFirestore get _db => _customDb ?? FirebaseFirestore.instance;
  final _uuid = const Uuid();
  final PairingAccessUpdate? _grantAccess;
  final PairingAccessUpdate? _revokeAccess;
  final Duration _pairingTokenWriteTimeout;
  final Duration _pairingRequestTimeout;

  PairingService({
    FirebaseFirestore? firestore,
    PairingAccessUpdate? grantAccess,
    PairingAccessUpdate? revokeAccess,
    Duration pairingTokenWriteTimeout = const Duration(seconds: 10),
    Duration pairingRequestTimeout = const Duration(seconds: 12),
  })  : _customDb = firestore,
        _grantAccess = grantAccess,
        _revokeAccess = revokeAccess,
        _pairingTokenWriteTimeout = pairingTokenWriteTimeout,
        _pairingRequestTimeout = pairingRequestTimeout;

  Future<void> _grantCaregiverAccess(String patientUid, String caregiverUid) =>
      (_grantAccess ?? CaregiverAccessService(firestore: _db).grantForPatient)(
        patientUid: patientUid,
        caregiverUid: caregiverUid,
      );

  Future<void> _revokeCaregiverAccess(String patientUid, String caregiverUid) =>
      (_revokeAccess ??
          CaregiverAccessService(firestore: _db).revokeForPatient)(
        patientUid: patientUid,
        caregiverUid: caregiverUid,
      );

  Future<T> _serializePatient<T>(
    String patientUid,
    Future<T> Function() operation,
  ) async {
    final previous = _patientOperations[patientUid];
    final completed = Completer<void>();
    _patientOperations[patientUid] = completed.future;
    try {
      if (previous != null) await previous;
      return await operation();
    } finally {
      completed.complete();
      if (identical(_patientOperations[patientUid], completed.future)) {
        _patientOperations.remove(patientUid);
      }
    }
  }

  /// Helper to generate human-readable pairing code (e.g. SPD-8F4K-91XQ)
  String _generatePairingCode() {
    const chars = '23456789ABCDEFGHJKLMNPQRSTUVWXYZ';
    final rnd = Random.secure();
    String code1 =
        List.generate(4, (_) => chars[rnd.nextInt(chars.length)]).join();
    String code2 =
        List.generate(4, (_) => chars[rnd.nextInt(chars.length)]).join();
    return 'SPD-$code1-$code2';
  }

  /// Sanitize raw QR scan input by removing outer quotes, URL decodings,
  /// leading/trailing whitespace, newlines, and BOM markers.
  static String sanitizeQrString(String raw) {
    var s = raw.trim();
    // Strip UTF-8 BOM if present
    if (s.startsWith('\uFEFF')) {
      s = s.substring(1).trim();
    }
    // URL-decode if % encoded
    if (s.contains('%')) {
      try {
        s = Uri.decodeComponent(s).trim();
      } catch (_) {}
    }
    // Strip wrapping quotes (single or double)
    while ((s.startsWith('"') && s.endsWith('"')) ||
        (s.startsWith("'") && s.endsWith("'"))) {
      if (s.length >= 2) {
        s = s.substring(1, s.length - 1).trim();
      } else {
        break;
      }
    }
    // Handle escaped quotes
    if (s.startsWith(r'\"') && s.endsWith(r'\"') && s.length >= 4) {
      s = s.substring(2, s.length - 2).trim();
    }
    return s;
  }

  /// Generate a 10-minute expiring QR token for a Patient
  Future<PairingTokenModel> generatePairingToken({
    required String patientUid,
    required String patientName,
    required String patientEmail,
  }) async {
    if (patientUid.trim().isEmpty) {
      throw StateError('Sign in as the patient to create a pairing QR code.');
    }
    final tokenId = _uuid.v4();
    final pairingCode = _generatePairingCode();
    final now = DateTime.now();
    final expiresAt = now.add(const Duration(minutes: 10));

    final qrMap = {
      'app': 'SmartDose',
      'type': 'pairing_token',
      'tokenId': tokenId,
      'code': pairingCode,
      'patientUid': patientUid,
      'patientName': patientName,
      'patientEmail': patientEmail,
      'expiresAt': expiresAt.toIso8601String(),
    };

    final qrPayload = jsonEncode(qrMap);

    // A QR is usable only after the caregiver can look up its saved token.
    // Offline Firestore writes can otherwise wait indefinitely for confirmation.
    await _db.collection('pairing_tokens').doc(tokenId).set({
      'tokenId': tokenId,
      'patientUid': patientUid,
      'patientName': patientName,
      'patientEmail': patientEmail,
      'pairingCode': pairingCode,
      'createdAt': now.toIso8601String(),
      'expiresAt': Timestamp.fromDate(expiresAt),
      'expiresAtIso': expiresAt.toIso8601String(),
      'isUsed': false,
    }).timeout(_pairingTokenWriteTimeout, onTimeout: () {
      throw TimeoutException(
        'Creating your pairing QR took too long. Check your internet connection and try again.',
        _pairingTokenWriteTimeout,
      );
    });

    return PairingTokenModel(
      tokenId: tokenId,
      patientUid: patientUid,
      patientName: patientName,
      patientEmail: patientEmail,
      pairingCode: pairingCode,
      expiresAt: expiresAt,
      qrPayload: qrPayload,
    );
  }

  /// Generate standard QR connection string / payload for a SmartDose hardware device
  static String generateDeviceQrPayload(String deviceId) {
    final devMap = {
      'app': 'SmartDose',
      'type': 'device_link',
      'deviceId': deviceId.trim().toUpperCase(),
      'model': 'SmartDose Dispenser Hub',
      'version': '2.5.0',
    };
    return jsonEncode(devMap);
  }

  /// Validate a scanned QR string or typed pairing code / device ID
  Future<Map<String, dynamic>> validatePairingToken(String rawInput) async {
    final clean = sanitizeQrString(rawInput);
    if (clean.isEmpty) {
      throw Exception('Scanned code is empty. Please try scanning again.');
    }

    String? detectedDeviceId;
    String? tokenId;
    String? pairingCode;

    // 1. Check if JSON payload
    if ((clean.startsWith('{') && clean.endsWith('}')) ||
        (clean.startsWith('{"') && clean.endsWith('"}'))) {
      try {
        final Map<String, dynamic> parsed = jsonDecode(clean);
        final app = parsed['app']?.toString();
        final type = parsed['type']?.toString();

        if (parsed['deviceId'] != null &&
            parsed['deviceId'].toString().trim().isNotEmpty) {
          detectedDeviceId = parsed['deviceId'].toString().trim().toUpperCase();
        }

        if (type == 'pairing_token' ||
            (app != null &&
                (app.toLowerCase() == 'smartdose' ||
                    app.toLowerCase() == 'smartpilldispenser'))) {
          tokenId = parsed['tokenId']?.toString();
          pairingCode = parsed['code']?.toString();
        }
      } catch (e) {
        if (clean.contains('"app"') ||
            clean.contains('"deviceId"') ||
            clean.contains('"tokenId"')) {
          throw Exception(
              'Malformed QR code JSON data. Please generate a fresh QR code.');
        }
      }
    }

    // 2. Check custom URI format (e.g. smartdose://device/SD-0119 or smartdose://pair?code=...)
    if (clean.toLowerCase().startsWith('smartdose://')) {
      final uri = Uri.tryParse(clean);
      if (uri != null) {
        if (uri.host == 'device' || uri.path.contains('device')) {
          detectedDeviceId = uri.pathSegments.isNotEmpty
              ? uri.pathSegments.last.toUpperCase()
              : uri.queryParameters['id']?.toUpperCase();
        } else if (uri.host == 'pair' || uri.path.contains('pair')) {
          pairingCode = uri.queryParameters['code'];
          tokenId = uri.queryParameters['tokenId'];
        }
      }
    }

    // 3. Check custom delimiter string formats
    if (clean.toUpperCase().startsWith('SMARTDOSE:DEVICE:')) {
      detectedDeviceId = clean.substring(17).trim().toUpperCase();
    } else if (clean.toUpperCase().startsWith('DEVICE:')) {
      detectedDeviceId = clean.substring(7).trim().toUpperCase();
    }

    // 4. Check raw device serial ID format (e.g. SD-0119, SD-0120)
    if (detectedDeviceId == null &&
        RegExp(r'^SD-[A-Z0-9]{3,8}$', caseSensitive: false).hasMatch(clean)) {
      detectedDeviceId = clean.toUpperCase();
    }

    // If Device ID detected, return as device connection payload
    if (detectedDeviceId != null) {
      Map<String, dynamic> devData = {};
      try {
        final devDoc =
            await _db.collection('devices').doc(detectedDeviceId).get();
        devData = devDoc.data() ?? {};
      } catch (e) {
        debugPrint('Device lookup in validatePairingToken notice: $e');
      }
      return {
        'type': 'device',
        'deviceId': detectedDeviceId,
        'model': devData['model'] ?? 'SmartDose Dispenser Hub',
        'status':
            HardwareService.isDeviceOnline(devData) ? 'online' : 'offline',
        'isOnline': HardwareService.isDeviceOnline(devData),
        'currentPatientUid': devData['patientUid'],
        'currentPatientName': devData['patientName'],
      };
    }

    // 5. Check pairing code formats (e.g. SPD-8F4K-91XQ or 8F4K91XQ)
    if (tokenId == null && pairingCode == null) {
      var candidate = clean.toUpperCase().replaceAll(' ', '');
      if (candidate.startsWith('SPD-')) {
        pairingCode = candidate;
      } else if (candidate.length == 8 &&
          RegExp(r'^[2-9A-HJ-NP-Z]{8}$').hasMatch(candidate)) {
        pairingCode =
            'SPD-${candidate.substring(0, 4)}-${candidate.substring(4)}';
      } else if (candidate.length == 10 && candidate.startsWith('SPD')) {
        pairingCode =
            'SPD-${candidate.substring(3, 7)}-${candidate.substring(7)}';
      }
    }

    if (tokenId == null && pairingCode == null) {
      throw Exception(
          'Invalid QR code format. Not a recognized SmartDose device or patient pairing code.');
    }

    // Fast direct document lookup for tokenId, fallback to pairingCode query
    DocumentSnapshot? tokenDoc;
    try {
      if (tokenId != null && tokenId.isNotEmpty) {
        final directDoc =
            await _db.collection('pairing_tokens').doc(tokenId).get();
        if (directDoc.exists) {
          tokenDoc = directDoc;
        }
      }
      if (tokenDoc == null && pairingCode != null && pairingCode.isNotEmpty) {
        final query = await _db
            .collection('pairing_tokens')
            .where('pairingCode', isEqualTo: pairingCode)
            .limit(1)
            .get();
        if (query.docs.isNotEmpty) {
          tokenDoc = query.docs.first;
        }
      }
    } catch (e) {
      debugPrint('Firestore pairing token lookup notice: $e');
    }

    if (tokenDoc == null || !tokenDoc.exists) {
      throw Exception(
          'Pairing code or QR token not found or has expired. Please verify the code and ask the patient to generate a new QR code.');
    }

    final doc = tokenDoc;
    final data = doc.data() as Map<String, dynamic>;

    final bool isUsed = data['isUsed'] ?? false;
    if (isUsed) {
      throw Exception('This QR code or pairing code has already been used.');
    }

    // Safely extract expiration date supporting Timestamp, String, or epoch int
    DateTime? expiresAt;
    final rawExpires = data['expiresAt'];
    if (rawExpires is Timestamp) {
      expiresAt = rawExpires.toDate();
    } else if (rawExpires is String) {
      expiresAt = DateTime.tryParse(rawExpires);
    } else if (rawExpires is int) {
      expiresAt = DateTime.fromMillisecondsSinceEpoch(rawExpires);
    }

    if (expiresAt == null && data['expiresAtIso'] != null) {
      expiresAt = DateTime.tryParse(data['expiresAtIso'].toString());
    }

    if (expiresAt != null && expiresAt.isBefore(DateTime.now())) {
      throw Exception(
          'This pairing code has expired. Please ask the patient to generate a new QR code.');
    }

    final patientUid = (data['patientUid'] ?? '').toString();
    if (patientUid.isEmpty) {
      throw Exception(
          'Invalid pairing token record: missing patient identifier.');
    }

    final patientDoc = await _db.collection('users').doc(patientUid).get();
    Map<String, dynamic> patientProfile = {
      'type': 'pairing_token',
      'patientUid': patientUid,
      'name': data['patientName'] ?? 'Patient',
      'email': data['patientEmail'] ?? '',
      'photoUrl': null,
      'age': null,
    };

    if (patientDoc.exists && patientDoc.data() != null) {
      final pData = patientDoc.data()!;
      patientProfile['name'] = pData['name'] ?? patientProfile['name'];
      patientProfile['email'] = pData['email'] ?? patientProfile['email'];
      patientProfile['photoUrl'] =
          pData['photoUrl'] ?? pData['profilePhotoUrl'];

      if (pData['dateOfBirth'] != null) {
        try {
          final dob = DateTime.parse(pData['dateOfBirth'].toString());
          patientProfile['age'] = DateTime.now().year - dob.year;
        } catch (_) {}
      }
    }

    // Check if patient is already linked with another caregiver
    try {
      final activePairings = await _db
          .collection('pairings')
          .where('patientUid', isEqualTo: patientUid)
          .get();
      final active =
          activePairings.docs.where((doc) => doc.data()['status'] == 'active');
      if (active.isNotEmpty) {
        final existing = active.first.data();
        patientProfile['isAlreadyLinked'] = true;
        patientProfile['existingCaregiverName'] =
            existing['caregiverName'] ?? 'Another Caregiver';
      } else {
        patientProfile['isAlreadyLinked'] = false;
      }
    } catch (_) {
      patientProfile['isAlreadyLinked'] = false;
    }

    return {
      'type': 'pairing_token',
      'tokenId': doc.id,
      ...patientProfile,
    };
  }

  static String describeDeviceConnectionError(Object error) {
    if (error is FirebaseException && error.code == 'permission-denied') {
      return 'This dispenser connection is not available for this account. Ask the patient to accept your caregiver connection, then try again.';
    }
    return error.toString().replaceAll('Exception: ', '');
  }

  /// Resolve the patient using the signed-in role and approved relationship.
  /// A caregiver's own UID is never a hardware patient fallback.
  Future<String> devicePatientForUser(String userUid,
      {String? patientUid}) async {
    final profile = await _db
        .collection('users')
        .doc(userUid)
        .get(const GetOptions(source: Source.server))
        .timeout(const Duration(seconds: 10));
    final role = (profile.data()?['role'] ?? '').toString().toLowerCase();
    final target = patientUid?.trim() ?? '';
    if (role == 'patient') {
      if (target.isNotEmpty && target != userUid) {
        throw Exception(
            'A patient can connect a dispenser only to their own account.');
      }
      return userUid;
    }
    if (role == 'caregiver') {
      final active = await getActivePairingForCaregiver(userUid);
      final linked = (active?['patientUid'] ?? '').toString().trim();
      if (linked.isEmpty || (target.isNotEmpty && target != linked)) {
        throw Exception(
            'Connect to your patient and have them approve the request before linking their dispenser.');
      }
      return linked;
    }
    throw Exception(
        'Sign in with a patient or caregiver account before connecting a dispenser.');
  }

  /// Link a SmartDose hardware device to a Patient Account.
  ///
  /// **Rules enforced here:**
  /// 1. If the device is already claimed by a *different* patient → throws a
  ///    clear rejection error. The current owner must unpair first.
  /// 2. If the device is unclaimed (or re-linking the same patient) → proceeds.
  /// 3. After linking, all 10 compartment docs are updated with this patient's
  ///    UID so their Pill Inventory is immediately populated in the app.
  Future<Map<String, dynamic>> linkDeviceToPatient({
    required String deviceId,
    required String patientUid,
    required String patientName,
    String? pairingCode,
  }) async {
    final cleanId = deviceId.trim().toUpperCase();
    if (pairingCode != null) {
      return DeviceProvisioningService()
          .claim(deviceId: cleanId, patientUid: patientUid, pin: pairingCode);
    }
    if (!RegExp(r'^SD-[A-Z0-9]{3,8}$|^SMARTDOSE').hasMatch(cleanId)) {
      throw Exception(
        'Invalid SmartDose device ID "$cleanId". '
        'Expected format: SD-0119 or SMARTDOSE_DEV_001.',
      );
    }

    final devDocRef = _db.collection('devices').doc(cleanId);
    final devDoc = await devDocRef.get(const GetOptions(source: Source.server));
    if (!devDoc.exists) {
      throw Exception(
          'Dispenser $cleanId has not registered yet. Power it on and connect it to Wi-Fi first.');
    }

    // ── GUARD: Reject if already claimed by a different patient ─────────────
    if (devDoc.exists && devDoc.data() != null) {
      final existingOwner =
          (devDoc.data()?['patientUid'] as String? ?? '').trim();
      final existingName =
          (devDoc.data()?['patientName'] as String? ?? 'another patient')
              .trim();

      if (existingOwner.isNotEmpty && existingOwner != patientUid) {
        // Device is actively owned — reject the new connection attempt
        throw Exception(
          'SmartDose Dispenser $cleanId is already connected to $existingName. '
          'The current patient must disconnect the device before a new account can be linked.',
        );
      }
    }

    // ── Write device document ────────────────────────────────────────────────
    await devDocRef.set({
      'deviceId': cleanId,
      'patientUid': patientUid,
      'patientName': patientName,
      'linkedAt': FieldValue.serverTimestamp(),
      'updatedAt': FieldValue.serverTimestamp(),
    }, SetOptions(merge: true));

    // ── Update users + patients collections ──────────────────────────────────
    await _db.collection('users').doc(patientUid).set({
      'deviceId': cleanId,
      'updatedAt': DateTime.now().toIso8601String(),
    }, SetOptions(merge: true));

    await _db.collection('patients').doc(patientUid).set({
      'deviceId': cleanId,
      'updatedAt': DateTime.now().toIso8601String(),
    }, SetOptions(merge: true));

    // ── Auto-assign ALL 10 compartments to this patient ──────────────────────
    // Assign unowned slots, retain this patient's configuration on relink,
    // and clear old medication data when transferring the same physical device.
    // Slots owned by another patient on a different device remain untouched.
    try {
      final batch = _db.batch();
      bool batchHasWrites = false;

      for (int slot = 1; slot <= 10; slot++) {
        final compRef = _db
            .collection('compartments')
            .doc(compartmentDocumentId(cleanId, slot));
        final compDoc = await compRef.get();

        final existingOwner = compDoc.exists
            ? ((compDoc.data()?['patientUid'] as String?) ?? '').trim()
            : '';

        final existingDeviceId =
            (compDoc.data()?['deviceId'] as String? ?? '').trim();
        final ownedBySomeoneElse = existingOwner.isNotEmpty &&
            existingOwner != patientUid &&
            existingDeviceId != cleanId;

        if (!ownedBySomeoneElse) {
          // Slot is either unowned or already this patient's — assign / refresh
          if (compDoc.exists) {
            batch.update(compRef, {
              'compartmentNumber': slot,
              'comp': 'C$slot',
              ...compartmentAssignmentFields(
                compDoc.data() ?? {},
                deviceId: cleanId,
                patientUid: patientUid,
                patientName: patientName,
              ),
            });
          } else {
            // Compartment doc missing — create a skeleton
            batch.set(
                compRef,
                {
                  'compartmentNumber': slot,
                  'comp': 'C$slot',
                  'medicationName': '',
                  'dosage': '',
                  'stockCount': 0,
                  'maxCapacity': 20,
                  'patientUid': patientUid,
                  'patientName': patientName,
                  'deviceId': cleanId,
                  'scheduleTime': '--:--',
                  'frequency': 'Daily',
                  'isActive': false,
                  'updatedAt': FieldValue.serverTimestamp(),
                },
                SetOptions(merge: true));
          }
          batchHasWrites = true;
          debugPrint('[Pairing] ${compRef.id} assigned to $patientUid');
        } else {
          debugPrint(
              '[Pairing] ${compRef.id} skipped — owned by $existingOwner');
        }
      }

      if (batchHasWrites) {
        await batch.commit();
        debugPrint(
            '[Pairing] ✅ Inventory assigned to $patientName ($patientUid)');
      }
    } catch (e) {
      // Non-fatal — inventory can be manually configured in the app
      debugPrint('[Pairing] Compartment auto-assign warning: $e');
    }

    return {
      'deviceId': cleanId,
      'status':
          HardwareService.isDeviceOnline(devDoc.data()) ? 'online' : 'offline',
      'isOnline': HardwareService.isDeviceOnline(devDoc.data()),
      'patientUid': patientUid,
      'patientName': patientName,
    };
  }

  /// Unpair a SmartDose hardware device from a Patient Account
  Future<void> unpairDevice({
    required String deviceId,
    required String patientUid,
  }) async {
    final cleanId = deviceId.trim().toUpperCase();
    await _db.collection('users').doc(patientUid).update({
      'deviceId': FieldValue.delete(),
    });
    await _db.collection('patients').doc(patientUid).update({
      'deviceId': FieldValue.delete(),
    });
    await _db.collection('devices').doc(cleanId).set({
      'patientUid': null,
      'patientName': null,
      'unpairedAt': FieldValue.serverTimestamp(),
    }, SetOptions(merge: true));
    final batch = _db.batch();
    for (int slot = 1; slot <= 10; slot++) {
      final compRef = _db
          .collection('compartments')
          .doc(compartmentDocumentId(cleanId, slot));
      final comp = await compRef.get();
      if (comp.data()?['deviceId'] == cleanId &&
          comp.data()?['patientUid'] == patientUid) {
        batch.update(compRef, {
          ..._clearedCompartmentFields,
          'patientUid': FieldValue.delete(),
          'patientName': FieldValue.delete(),
          'updatedAt': FieldValue.serverTimestamp(),
        });
      }
    }
    await batch.commit();
  }

  static const Map<String, dynamic> _clearedCompartmentFields = {
    'medicationName': '',
    'dosage': '',
    'stockCount': 0,
    'scheduleTime': '--:--',
    'isActive': false,
  };

  /// Same-patient relinks keep configuration. Ownership transfers require setup.
  static Map<String, dynamic> compartmentAssignmentFields(
    Map<String, dynamic> compartment, {
    required String deviceId,
    required String patientUid,
    required String patientName,
  }) {
    final previousOwner = (compartment['patientUid'] as String? ?? '').trim();
    final sameDevice = compartment['deviceId'] == deviceId;
    return {
      'patientUid': patientUid,
      'patientName': patientName,
      'deviceId': deviceId,
      'updatedAt': FieldValue.serverTimestamp(),
      if (sameDevice && previousOwner.isNotEmpty && previousOwner != patientUid)
        ..._clearedCompartmentFields,
    };
  }

  /// Caregiver sends a connection request to Patient
  Future<void> sendPairingRequest({
    required String patientUid,
    required String patientName,
    required String caregiverUid,
    required String caregiverName,
    required String caregiverEmail,
    required String relationship,
    String? caregiverPhoto,
    String? tokenId,
  }) {
    final pending = _pendingRequests[_db] ??= {};
    final key = jsonEncode([caregiverUid, patientUid]);
    var operation = pending[key];
    if (operation == null) {
      operation = _sendPairingRequest(
        patientUid: patientUid,
        patientName: patientName,
        caregiverUid: caregiverUid,
        caregiverName: caregiverName,
        caregiverEmail: caregiverEmail,
        relationship: relationship,
        caregiverPhoto: caregiverPhoto,
        tokenId: tokenId,
      );
      pending[key] = operation;
      final retainedOperation = operation;
      void clear() {
        if (identical(pending[key], retainedOperation)) pending.remove(key);
      }

      unawaited(operation.then<void>((_) => clear(),
          onError: (Object _, StackTrace __) => clear()));
    }
    // A timeout does not cancel a Firestore write. Keep its original future so
    // reopening or retrying this dialog cannot enqueue a second request.
    return operation.timeout(_pairingRequestTimeout, onTimeout: () {
      throw TimeoutException(
          'The connection request has not been confirmed yet. Check your connection and try again.');
    });
  }

  Future<void> _sendPairingRequest({
    required String patientUid,
    required String patientName,
    required String caregiverUid,
    required String caregiverName,
    required String caregiverEmail,
    required String relationship,
    String? caregiverPhoto,
    String? tokenId,
  }) async {
    // 1. Check if caregiver already has an active linked patient
    final cgPairings = await _db
        .collection('pairings')
        .where('caregiverUid', isEqualTo: caregiverUid)
        .get(const GetOptions(source: Source.server))
        .timeout(_pairingRequestTimeout);
    if (cgPairings.docs.any((doc) => doc.data()['status'] == 'active')) {
      throw Exception(
          'You are already linked to a patient. Pairing connects a patient and caregiver based on their assigned roles. Please unlink your current patient before connecting with another.');
    }

    // 2. Check if patient already has an active linked caregiver
    final ptPairings = await _db
        .collection('pairings')
        .where('patientUid', isEqualTo: patientUid)
        .get(const GetOptions(source: Source.server))
        .timeout(_pairingRequestTimeout);
    if (ptPairings.docs.any((doc) => doc.data()['status'] == 'active')) {
      throw Exception(
          'This patient is already linked with a caregiver. Pairing connects a patient and caregiver based on their assigned roles.');
    }

    // 3. Check if pending request already exists
    final existing = await _db
        .collection('pairing_requests')
        .where('patientUid', isEqualTo: patientUid)
        .where('caregiverUid', isEqualTo: caregiverUid)
        .where('status', isEqualTo: 'pending')
        .get(const GetOptions(source: Source.server))
        .timeout(_pairingRequestTimeout);

    if (existing.docs.isNotEmpty) {
      throw Exception(
          'A connection request is already pending approval by the patient.');
    }

    // Lookup caregiver's phone number from user document if available
    String caregiverPhone = '';
    try {
      final cgDoc = await _db
          .collection('users')
          .doc(caregiverUid)
          .get(const GetOptions(source: Source.server))
          .timeout(_pairingRequestTimeout);
      final cgData = cgDoc.data();
      caregiverPhone =
          (cgData?['phone'] ?? cgData?['phoneNumber'] ?? '').toString().trim();
      if (caregiverPhone.contains('@')) caregiverPhone = '';
    } catch (_) {}

    final reqRef = await _db.collection('pairing_requests').add({
      'patientUid': patientUid,
      'patientName': patientName,
      'caregiverUid': caregiverUid,
      'caregiverName': caregiverName,
      'caregiverEmail': caregiverEmail,
      'caregiverPhone': caregiverPhone,
      'caregiverPhoto': caregiverPhoto,
      'relationship': relationship,
      'tokenId': tokenId,
      'status': 'pending',
      'requestedAt': FieldValue.serverTimestamp(),
    });

    // Notification delivery cannot hold a successfully saved request open.
    unawaited(() async {
      try {
        await Future.wait([
          _db
              .collection('notifications')
              .doc(patientUid)
              .collection('items')
              .add({
            'title': 'New Pairing Request',
            'body':
                '$caregiverName sent you a pairing request ($relationship).',
            'type': 'pairing_request',
            'requestId': reqRef.id,
            'patientUid': patientUid,
            'patientName': patientName,
            'caregiverUid': caregiverUid,
            'caregiverName': caregiverName,
            'caregiverEmail': caregiverEmail,
            'caregiverPhoto': caregiverPhoto,
            'relationship': relationship,
            'status': 'pending',
            'isRead': false,
            'createdAt': FieldValue.serverTimestamp(),
          }),
          _db
              .collection('notifications')
              .doc(caregiverUid)
              .collection('items')
              .add({
            'title': 'Pairing Request Sent',
            'body':
                'Connection request sent to $patientName ($relationship). Awaiting patient approval.',
            'type': 'pairing_request',
            'requestId': reqRef.id,
            'patientUid': patientUid,
            'patientName': patientName,
            'caregiverUid': caregiverUid,
            'caregiverName': caregiverName,
            'caregiverEmail': caregiverEmail,
            'caregiverPhoto': caregiverPhoto,
            'relationship': relationship,
            'status': 'pending',
            'isRead': false,
            'createdAt': FieldValue.serverTimestamp(),
          }),
        ]).timeout(const Duration(seconds: 10));
      } catch (e) {
        debugPrint('Error sending pairing notification: $e');
      }
    }());
  }

  /// Stream incoming pending caregiver requests for a patient
  Stream<List<Map<String, dynamic>>> getPendingRequestsStream(
      String patientUid) {
    return _db
        .collection('pairing_requests')
        .where('patientUid', isEqualTo: patientUid)
        .where('status', isEqualTo: 'pending')
        .snapshots()
        .map((snapshot) {
      return snapshot.docs.map((doc) {
        return {
          'requestId': doc.id,
          ...doc.data(),
        };
      }).toList();
    });
  }

  /// Patient consent grants the linked caregiver access without another role.
  /// The stored request is authoritative; notifications contain display data only.
  Future<void> approvePairingRequest(
    String requestId,
    Map<String, dynamic> requestData,
  ) async {
    final request = await _db
        .collection('pairing_requests')
        .doc(requestId)
        .get(const GetOptions(source: Source.server));
    final patientUid = (request.data()?['patientUid'] ?? '').toString().trim();
    if (patientUid.isEmpty) {
      throw Exception(
          'Pairing request not found. Ask the caregiver to send a new request.');
    }
    await _serializePatient(
        patientUid, () => _approvePairingRequest(requestId));
  }

  Future<void> _approvePairingRequest(
    String requestId,
  ) async {
    final requestRef = _db.collection('pairing_requests').doc(requestId);
    final request =
        await requestRef.get(const GetOptions(source: Source.server));
    if (!request.exists || request.data() == null) {
      throw Exception(
          'Pairing request not found. Ask the caregiver to send a new request.');
    }
    final data = request.data()!;
    if (data['status'] != 'pending' && data['status'] != 'approved') {
      throw Exception('This pairing request is no longer available.');
    }
    final patientUid = (data['patientUid'] ?? '').toString().trim();
    final caregiverUid = (data['caregiverUid'] ?? '').toString().trim();
    if (patientUid.isEmpty ||
        caregiverUid.isEmpty ||
        patientUid == caregiverUid) {
      throw Exception(
          'The pairing request has invalid patient or caregiver details.');
    }
    final patientName = data['patientName'] ?? 'Patient';
    final caregiverName = data['caregiverName'] ?? 'Caregiver';
    final caregiverEmail = data['caregiverEmail'] ?? '';
    final relationship = data['relationship'] ?? 'Primary Caregiver';

    // Reuse the same relationship after a network failure or an older app's
    // random document ID. A retry must not create a second pairing.
    final patientPairings = await _db
        .collection('pairings')
        .where('patientUid', isEqualTo: patientUid)
        .get();
    DocumentReference<Map<String, dynamic>>? existingPairing;
    for (final pairing in patientPairings.docs) {
      if (pairing.data()['status'] != 'active') continue;
      if (pairing.data()['caregiverUid'] != caregiverUid) {
        throw Exception(
            'Unlink your existing caregiver before accepting another request.');
      }
      existingPairing ??= pairing.reference;
    }
    final caregiverPairings = await _db
        .collection('pairings')
        .where('caregiverUid', isEqualTo: caregiverUid)
        .get();
    for (final pairing in caregiverPairings.docs) {
      if (pairing.data()['status'] != 'active') continue;
      if (pairing.data()['patientUid'] != patientUid) {
        throw Exception(
            'This caregiver is already paired with another patient.');
      }
      existingPairing ??= pairing.reference;
    }
    final pairingRef =
        existingPairing ?? _db.collection('pairings').doc(requestId);

    String caregiverPhone = (data['caregiverPhone'] ?? '').toString().trim();
    if (caregiverPhone.contains('@')) caregiverPhone = '';
    if (caregiverPhone.isEmpty) {
      final caregiverProfile =
          await _db.collection('users').doc(caregiverUid).get();
      final profile = caregiverProfile.data();
      caregiverPhone = (profile?['phone'] ?? profile?['phoneNumber'] ?? '')
          .toString()
          .trim();
      if (caregiverPhone.contains('@')) caregiverPhone = '';
    }

    // Keep the relationship and profile pointers consistent. Rules validate the
    // patient's cross-account pointer against this pairing in the same batch.
    final batch = _db.batch();
    batch.set(
        pairingRef,
        {
          'patientUid': patientUid,
          'patientName': patientName,
          'caregiverUid': caregiverUid,
          'caregiverName': caregiverName,
          'caregiverEmail': caregiverEmail,
          'caregiverPhone': caregiverPhone,
          'caregiverPhoto': data['caregiverPhoto'],
          'relationship': relationship,
          'role': 'Primary Caregiver',
          'status': 'active',
          'requestId': requestId,
          if (existingPairing == null)
            'createdAt': FieldValue.serverTimestamp(),
          'lastActive': FieldValue.serverTimestamp(),
        },
        SetOptions(merge: true));
    batch.set(
        _db.collection('users').doc(patientUid),
        {
          'linkedCaregiverUid': caregiverUid,
          'linkedCaregiverName': caregiverName,
          'pairingId': pairingRef.id,
          'updatedAt': FieldValue.serverTimestamp(),
        },
        SetOptions(merge: true));
    batch.set(
        _db.collection('users').doc(caregiverUid),
        {
          'linkedPatientUid': patientUid,
          'linkedPatientName': patientName,
          'pairingId': pairingRef.id,
          'updatedAt': FieldValue.serverTimestamp(),
        },
        SetOptions(merge: true));
    batch.set(
        _db.collection('patients').doc(patientUid),
        {
          'caregiverIds': [caregiverUid],
          'primaryCaregiverUid': caregiverUid,
          'updatedAt': FieldValue.serverTimestamp(),
        },
        SetOptions(merge: true));
    await batch.commit();

    // Do not report a completed connection while device access is still denied.
    // Retrying approval repairs a failed sync using the existing pairing above.
    await _grantCaregiverAccess(patientUid, caregiverUid);
    // Keep failed syncs in the pending requests screen so the patient can retry.
    await requestRef.update({
      'status': 'approved',
      'approvedAt': FieldValue.serverTimestamp(),
    });

    final tokenId = data['tokenId'];
    if (tokenId is String && tokenId.isNotEmpty) {
      try {
        await _db.collection('pairing_tokens').doc(tokenId).update({
          'isUsed': true,
          'usedByUid': caregiverUid,
          'usedAt': FieldValue.serverTimestamp(),
        });
      } catch (e) {
        debugPrint('Pairing token cleanup warning: $e');
      }
    }

    // These display records do not grant access. Reuse a deterministic contact
    // so retrying an approved request does not duplicate SMS recipients.
    try {
      await _db.collection('contacts').doc('pairing_${pairingRef.id}').set({
        'patientUid': patientUid,
        'patientName': patientName,
        'name': caregiverName,
        'phone': caregiverPhone,
        'email': caregiverEmail,
        'relationship': relationship,
        'caregiverUid': caregiverUid,
        'isPrimary': true,
        'createdAt': FieldValue.serverTimestamp(),
      }, SetOptions(merge: true));
      await _db
          .collection('notifications')
          .doc(caregiverUid)
          .collection('items')
          .doc('pairing_accepted_$requestId')
          .set({
        'title': 'Pairing Request Accepted',
        'body':
            '$patientName accepted your pairing request. You can now manage medication and monitor adherence.',
        'type': 'pairing_update',
        'isRead': false,
        'createdAt': FieldValue.serverTimestamp(),
      });
      for (final uid in [patientUid, caregiverUid]) {
        final notifications = await _db
            .collection('notifications')
            .doc(uid)
            .collection('items')
            .where('requestId', isEqualTo: requestId)
            .get();
        for (final notification in notifications.docs) {
          await notification.reference
              .update({'status': 'approved', 'isRead': true});
        }
      }
    } catch (e) {
      debugPrint('Pairing notification/contact warning: $e');
    }
  }

  /// Patient rejects a caregiver request
  Future<void> rejectPairingRequest(String requestId,
      {String? caregiverUid, String? patientName, String? patientUid}) async {
    await _db.collection('pairing_requests').doc(requestId).update({
      'status': 'rejected',
      'rejectedAt': FieldValue.serverTimestamp(),
    });

    if (caregiverUid != null && caregiverUid.isNotEmpty) {
      try {
        await _db
            .collection('notifications')
            .doc(caregiverUid)
            .collection('items')
            .add({
          'title': 'Pairing Request Declined',
          'body':
              '${patientName ?? 'The patient'} declined the pairing request.',
          'type': 'pairing_update',
          'isRead': false,
          'createdAt': FieldValue.serverTimestamp(),
        });
      } catch (_) {}
    }

    // Sync status on any existing pairing_request notification items
    final targetUids = <String>[
      if (patientUid != null && patientUid.isNotEmpty) patientUid,
      if (caregiverUid != null && caregiverUid.isNotEmpty) caregiverUid
    ];
    for (final uid in targetUids) {
      try {
        final notifs = await _db
            .collection('notifications')
            .doc(uid)
            .collection('items')
            .where('requestId', isEqualTo: requestId)
            .get();
        for (final doc in notifs.docs) {
          await doc.reference.update({'status': 'rejected', 'isRead': true});
        }
      } catch (_) {}
    }
  }

  /// Stream of active connected caregivers for a patient (strictly scoped by patientUid)
  Stream<List<Map<String, dynamic>>> getConnectedCaregiversStream(
      String patientUid) {
    if (patientUid.isEmpty) return Stream.value([]);
    return _db
        .collection('pairings')
        .where('patientUid', isEqualTo: patientUid)
        .snapshots()
        .asyncMap((snapshot) async {
      final list = <Map<String, dynamic>>[];
      for (final doc in snapshot.docs) {
        final data = doc.data();
        if (data['status'] != 'active') continue;
        String phone =
            (data['caregiverPhone'] ?? data['phone'] ?? '').toString().trim();
        if (phone.contains('@')) phone = '';
        final cgUid = (data['caregiverUid'] ?? '').toString();
        if (phone.isEmpty && cgUid.isNotEmpty) {
          try {
            final cgDoc = await _db
                .collection('users')
                .doc(cgUid)
                .get()
                .timeout(const Duration(seconds: 8));
            final cgData = cgDoc.data();
            phone = (cgData?['phone'] ?? cgData?['phoneNumber'] ?? '')
                .toString()
                .trim();
            if (phone.contains('@')) phone = '';
          } catch (_) {}
        }
        list.add({
          'pairingId': doc.id,
          'caregiverName': data['caregiverName'] ?? 'Caregiver',
          'caregiverEmail': data['caregiverEmail'] ?? '',
          'relationship': data['relationship'] ?? 'Primary Caregiver',
          'role': data['role'] ?? 'Primary Caregiver',
          'lastActive': data['lastActive'] ?? data['createdAt'],
          ...data,
          'caregiverPhone': phone,
        });
      }
      return list;
    });
  }

  /// Stream of active connected patients for a caregiver (strictly scoped by caregiverUid)
  Stream<List<Map<String, dynamic>>> getConnectedPatientsStream(
      String caregiverUid) {
    if (caregiverUid.isEmpty) return Stream.value([]);
    return _db
        .collection('pairings')
        .where('caregiverUid', isEqualTo: caregiverUid)
        .snapshots()
        .map((snapshot) {
      return snapshot.docs
          .where((doc) => doc.data()['status'] == 'active')
          .map((doc) {
        return {
          'pairingId': doc.id,
          ...doc.data(),
        };
      }).toList();
    });
  }

  /// Look up active pairing for a patient
  Future<Map<String, dynamic>?> getActivePairingForPatient(
      String patientUid) async {
    if (patientUid.isEmpty) return null;
    try {
      final snap = await _db
          .collection('pairings')
          .where('patientUid', isEqualTo: patientUid)
          .get(const GetOptions(source: Source.server))
          .timeout(const Duration(seconds: 10));
      final active = snap.docs.where((doc) => doc.data()['status'] == 'active');
      if (active.isNotEmpty) {
        return {'pairingId': active.first.id, ...active.first.data()};
      }
    } catch (_) {}
    return null;
  }

  /// Look up active pairing for a caregiver
  Future<Map<String, dynamic>?> getActivePairingForCaregiver(
      String caregiverUid) async {
    if (caregiverUid.isEmpty) return null;
    try {
      final snap = await _db
          .collection('pairings')
          .where('caregiverUid', isEqualTo: caregiverUid)
          .get(const GetOptions(source: Source.server))
          .timeout(const Duration(seconds: 10));
      final active = snap.docs.where((doc) => doc.data()['status'] == 'active');
      if (active.isNotEmpty) {
        return {'pairingId': active.first.id, ...active.first.data()};
      }
    } catch (_) {}
    return null;
  }

  /// Revoke hardware access before removing the patient-approved relationship.
  Future<void> unlinkPairing({
    required String pairingId,
    required String patientUid,
    required String caregiverUid,
  }) =>
      _serializePatient(
          patientUid,
          () => _unlinkPairing(
                pairingId: pairingId,
                patientUid: patientUid,
                caregiverUid: caregiverUid,
              ));

  Future<void> _unlinkPairing({
    required String pairingId,
    required String patientUid,
    required String caregiverUid,
  }) async {
    if (patientUid.isEmpty ||
        caregiverUid.isEmpty ||
        patientUid == caregiverUid) {
      throw Exception(
          'The patient and caregiver connection details are missing.');
    }
    final pairingRefs = <String, DocumentReference<Map<String, dynamic>>>{};
    if (pairingId.isNotEmpty) {
      final ref = _db.collection('pairings').doc(pairingId);
      final pairing = await ref.get(const GetOptions(source: Source.server));
      if (pairing.exists) {
        final data = pairing.data()!;
        if (data['patientUid'] != patientUid ||
            data['caregiverUid'] != caregiverUid) {
          throw Exception(
              'This connection no longer matches the patient and caregiver.');
        }
        pairingRefs[ref.id] = ref;
      }
    }
    final relatedPairings = await _db
        .collection('pairings')
        .where('patientUid', isEqualTo: patientUid)
        .where('caregiverUid', isEqualTo: caregiverUid)
        .get();
    for (final pairing in relatedPairings.docs) {
      pairingRefs[pairing.id] = pairing.reference;
    }
    if (pairingRefs.isEmpty) {
      // A stale screen may refer to an already removed connection. Revoke only
      // that former caregiver; never clear a newer relationship's profile.
      await _revokeCaregiverAccess(patientUid, caregiverUid);
      return;
    }
    // Read cleanup targets before revocation removes medication-data access.
    final requests = await _db
        .collection('pairing_requests')
        .where('patientUid', isEqualTo: patientUid)
        .where('caregiverUid', isEqualTo: caregiverUid)
        .get();
    final contacts = await _db
        .collection('contacts')
        .where('patientUid', isEqualTo: patientUid)
        .where('caregiverUid', isEqualTo: caregiverUid)
        .get();

    // Failure must leave the relationship available so the user can retry.
    await _revokeCaregiverAccess(patientUid, caregiverUid);

    final batch = _db.batch();
    batch.update(_db.collection('users').doc(patientUid), {
      'linkedCaregiverUid': FieldValue.delete(),
      'linkedCaregiverName': FieldValue.delete(),
      'pairingId': FieldValue.delete(),
      'updatedAt': FieldValue.serverTimestamp(),
    });
    batch.set(
        _db.collection('patients').doc(patientUid),
        {
          'caregiverIds': [],
          'primaryCaregiverUid': FieldValue.delete(),
          'updatedAt': FieldValue.serverTimestamp(),
        },
        SetOptions(merge: true));
    batch.update(_db.collection('users').doc(caregiverUid), {
      'linkedPatientUid': FieldValue.delete(),
      'linkedPatientName': FieldValue.delete(),
      'pairingId': FieldValue.delete(),
      'updatedAt': FieldValue.serverTimestamp(),
    });
    for (final request in requests.docs) {
      batch.update(request.reference, {
        'status': 'unlinked',
        'unlinkedAt': FieldValue.serverTimestamp(),
      });
    }
    for (final contact in contacts.docs) {
      batch.delete(contact.reference);
    }
    // Rules can validate counterpart profile cleanup against the pre-delete
    // pairing because all cleanup and relationship deletes commit together.
    for (final ref in pairingRefs.values) {
      batch.delete(ref);
    }
    await batch.commit();
  }

  /// Never delete the relationship if required access revocation fails.
  Future<void> removePairing(String pairingId) async {
    final pairing = await _db
        .collection('pairings')
        .doc(pairingId)
        .get(const GetOptions(source: Source.server));
    if (!pairing.exists || pairing.data() == null) return;
    final data = pairing.data()!;
    await unlinkPairing(
      pairingId: pairingId,
      patientUid: (data['patientUid'] ?? '').toString(),
      caregiverUid: (data['caregiverUid'] ?? '').toString(),
    );
  }

  /// Update caregiver role (Primary Caregiver vs Family Member)
  Future<void> updateCaregiverRole(String pairingId, String newRole) async {
    await _db.collection('pairings').doc(pairingId).update({
      'role': newRole,
      'updatedAt': FieldValue.serverTimestamp(),
    });
  }
}
