import 'dart:async';
import 'dart:convert';
import 'dart:math';
import 'package:flutter/foundation.dart';
import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:uuid/uuid.dart';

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
  final FirebaseFirestore? _customDb;
  FirebaseFirestore get _db => _customDb ?? FirebaseFirestore.instance;
  final _uuid = const Uuid();

  PairingService({FirebaseFirestore? firestore}) : _customDb = firestore;

  /// Helper to generate human-readable pairing code (e.g. SPD-8F4K-91XQ)
  String _generatePairingCode() {
    const chars = '23456789ABCDEFGHJKLMNPQRSTUVWXYZ';
    final rnd = Random();
    String code1 = List.generate(4, (_) => chars[rnd.nextInt(chars.length)]).join();
    String code2 = List.generate(4, (_) => chars[rnd.nextInt(chars.length)]).join();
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

    try {
      await _db.collection('pairing_tokens').doc(tokenId).set({
        'tokenId': tokenId,
        'patientUid': patientUid,
        'patientName': patientName,
        'patientEmail': patientEmail,
        'pairingCode': pairingCode,
        'createdAt': DateTime.now().toIso8601String(),
        'expiresAt': Timestamp.fromDate(expiresAt),
        'expiresAtIso': expiresAt.toIso8601String(),
        'isUsed': false,
      });
    } catch (e) {
      debugPrint('Pairing tokens Firestore write skipped or warning: $e');
    }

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

        if (parsed['deviceId'] != null && parsed['deviceId'].toString().trim().isNotEmpty) {
          detectedDeviceId = parsed['deviceId'].toString().trim().toUpperCase();
        }

        if (type == 'pairing_token' ||
            (app != null && (app.toLowerCase() == 'smartdose' || app.toLowerCase() == 'smartpilldispenser'))) {
          tokenId = parsed['tokenId']?.toString();
          pairingCode = parsed['code']?.toString();
        }
      } catch (e) {
        if (clean.contains('"app"') || clean.contains('"deviceId"') || clean.contains('"tokenId"')) {
          throw Exception('Malformed QR code JSON data. Please generate a fresh QR code.');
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
    if (detectedDeviceId == null && RegExp(r'^SD-[A-Z0-9]{3,8}$', caseSensitive: false).hasMatch(clean)) {
      detectedDeviceId = clean.toUpperCase();
    }

    // If Device ID detected, return as device connection payload
    if (detectedDeviceId != null) {
      Map<String, dynamic> devData = {};
      try {
        final devDoc = await _db.collection('devices').doc(detectedDeviceId).get();
        devData = devDoc.data() ?? {};
      } catch (e) {
        debugPrint('Device lookup in validatePairingToken notice: $e');
      }
      return {
        'type': 'device',
        'deviceId': detectedDeviceId,
        'model': devData['model'] ?? 'SmartDose Dispenser Hub',
        'status': devData['status'] ?? 'online',
        'isOnline': devData['isOnline'] ?? true,
        'currentPatientUid': devData['patientUid'],
        'currentPatientName': devData['patientName'],
      };
    }

    // 5. Check pairing code formats (e.g. SPD-8F4K-91XQ or 8F4K91XQ)
    if (tokenId == null && pairingCode == null) {
      var candidate = clean.toUpperCase().replaceAll(' ', '');
      if (candidate.startsWith('SPD-')) {
        pairingCode = candidate;
      } else if (candidate.length == 8 && RegExp(r'^[2-9A-HJ-NP-Z]{8}$').hasMatch(candidate)) {
        pairingCode = 'SPD-${candidate.substring(0, 4)}-${candidate.substring(4)}';
      } else if (candidate.length == 10 && candidate.startsWith('SPD')) {
        pairingCode = 'SPD-${candidate.substring(3, 7)}-${candidate.substring(7)}';
      }
    }

    if (tokenId == null && pairingCode == null) {
      throw Exception('Invalid QR code format. Not a recognized SmartDose device or patient pairing code.');
    }

    // Fast direct document lookup for tokenId, fallback to pairingCode query
    DocumentSnapshot? tokenDoc;
    try {
      if (tokenId != null && tokenId.isNotEmpty) {
        final directDoc = await _db.collection('pairing_tokens').doc(tokenId).get();
        if (directDoc.exists) {
          tokenDoc = directDoc;
        }
      }
      if (tokenDoc == null && pairingCode != null && pairingCode.isNotEmpty) {
        final query = await _db.collection('pairing_tokens').where('pairingCode', isEqualTo: pairingCode).limit(1).get();
        if (query.docs.isNotEmpty) {
          tokenDoc = query.docs.first;
        }
      }
    } catch (e) {
      debugPrint('Firestore pairing token lookup notice: $e');
    }

    if (tokenDoc == null || !tokenDoc.exists) {
      throw Exception('Pairing code or QR token not found or has expired. Please verify the code and ask the patient to generate a new QR code.');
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
      throw Exception('This pairing code has expired. Please ask the patient to generate a new QR code.');
    }

    final patientUid = (data['patientUid'] ?? '').toString();
    if (patientUid.isEmpty) {
      throw Exception('Invalid pairing token record: missing patient identifier.');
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
      patientProfile['photoUrl'] = pData['photoUrl'] ?? pData['profilePhotoUrl'];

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
          .limit(1)
          .get();
      if (activePairings.docs.isNotEmpty) {
        final existing = activePairings.docs.first.data();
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
  }) async {
    final cleanId = deviceId.trim().toUpperCase();
    if (!RegExp(r'^SD-[A-Z0-9]{3,8}$|^SMARTDOSE').hasMatch(cleanId)) {
      throw Exception(
        'Invalid SmartDose device ID "$cleanId". '
        'Expected format: SD-0119 or SMARTDOSE_DEV_001.',
      );
    }

    final devDocRef = _db.collection('devices').doc(cleanId);
    final devDoc = await devDocRef.get();

    // ── GUARD: Reject if already claimed by a different patient ─────────────
    if (devDoc.exists && devDoc.data() != null) {
      final existingOwner = (devDoc.data()?['patientUid'] as String? ?? '').trim();
      final existingName  = (devDoc.data()?['patientName'] as String? ?? 'another patient').trim();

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
      'deviceId':       cleanId,
      'patientUid':     patientUid,
      'patientName':    patientName,
      'status':         'online',
      'isOnline':       true,
      'model':          devDoc.data()?['model'] ?? 'SmartDose Dispenser Hub',
      'firmwareVersion':devDoc.data()?['firmwareVersion'] ?? 'v2.5.0',
      'lastHeartbeat':  FieldValue.serverTimestamp(),
      'linkedAt':       FieldValue.serverTimestamp(),
      'updatedAt':      FieldValue.serverTimestamp(),
    }, SetOptions(merge: true));

    // ── Update users + patients collections ──────────────────────────────────
    await _db.collection('users').doc(patientUid).set({
      'deviceId':  cleanId,
      'updatedAt': DateTime.now().toIso8601String(),
    }, SetOptions(merge: true));

    await _db.collection('patients').doc(patientUid).set({
      'deviceId':  cleanId,
      'updatedAt': DateTime.now().toIso8601String(),
    }, SetOptions(merge: true));

    // ── Auto-assign ALL 10 compartments to this patient ──────────────────────
    // Every patient who connects gets all 10 compartment docs pointed at their
    // UID so the Pill Inventory tab is immediately populated.
    // We read each compartment and only write if:
    //   a) it is unowned (empty patientUid), OR
    //   b) it already belongs to this same patient (re-link / refresh).
    // Any slot already owned by a *different* patient is left untouched.
    try {
      final batch = _db.batch();
      bool batchHasWrites = false;

      for (int slot = 1; slot <= 10; slot++) {
        final compRef = _db.collection('compartments').doc('comp_$slot');
        final compDoc = await compRef.get();

        final existingOwner = compDoc.exists
            ? ((compDoc.data()?['patientUid'] as String?) ?? '').trim()
            : '';

        final ownedBySomeoneElse =
            existingOwner.isNotEmpty && existingOwner != patientUid;

        if (!ownedBySomeoneElse) {
          // Slot is either unowned or already this patient's — assign / refresh
          if (compDoc.exists) {
            batch.update(compRef, {
              'patientUid':  patientUid,
              'patientName': patientName,
              'deviceId':    cleanId,
              'updatedAt':   FieldValue.serverTimestamp(),
            });
          } else {
            // Compartment doc missing — create a skeleton
            batch.set(compRef, {
              'compartmentNumber': slot,
              'comp':              'C$slot',
              'medicationName':    '',
              'dosage':            '1 tablet',
              'stockCount':        0,
              'maxCapacity':       30,
              'patientUid':        patientUid,
              'patientName':       patientName,
              'deviceId':          cleanId,
              'scheduleTime':      '--:--',
              'frequency':         'Daily',
              'isActive':          true,
              'updatedAt':         FieldValue.serverTimestamp(),
            }, SetOptions(merge: true));
          }
          batchHasWrites = true;
          debugPrint('[Pairing] comp_$slot assigned to $patientUid');
        } else {
          debugPrint('[Pairing] comp_$slot skipped — owned by $existingOwner');
        }
      }

      if (batchHasWrites) {
        await batch.commit();
        debugPrint('[Pairing] ✅ Inventory assigned to $patientName ($patientUid)');
      }
    } catch (e) {
      // Non-fatal — inventory can be manually configured in the app
      debugPrint('[Pairing] Compartment auto-assign warning: $e');
    }

    return {
      'deviceId':    cleanId,
      'status':      'online',
      'isOnline':    true,
      'patientUid':  patientUid,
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
  }) async {
    // 1. Check if caregiver already has an active linked patient
    final cgPairings = await _db
        .collection('pairings')
        .where('caregiverUid', isEqualTo: caregiverUid)
        .limit(1)
        .get();
    if (cgPairings.docs.isNotEmpty) {
      throw Exception(
          'You are already linked to a patient. Pairing connects a patient and caregiver based on their assigned roles. Please unlink your current patient before connecting with another.');
    }

    // 2. Check if patient already has an active linked caregiver
    final ptPairings = await _db
        .collection('pairings')
        .where('patientUid', isEqualTo: patientUid)
        .limit(1)
        .get();
    if (ptPairings.docs.isNotEmpty) {
      throw Exception(
          'This patient is already linked with a caregiver. Pairing connects a patient and caregiver based on their assigned roles.');
    }

    // 3. Check if pending request already exists
    final existing = await _db
        .collection('pairing_requests')
        .where('patientUid', isEqualTo: patientUid)
        .where('caregiverUid', isEqualTo: caregiverUid)
        .where('status', isEqualTo: 'pending')
        .get();

    if (existing.docs.isNotEmpty) {
      throw Exception('A connection request is already pending approval by the patient.');
    }

    // Lookup caregiver's phone number from user document if available
    String caregiverPhone = '';
    try {
      final cgDoc = await _db.collection('users').doc(caregiverUid).get();
      final cgData = cgDoc.data();
      caregiverPhone = (cgData?['phone'] ?? cgData?['phoneNumber'] ?? '').toString().trim();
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

    // Add pairing request to both patient and caregiver notifications systems
    try {
      await _db
          .collection('notifications')
          .doc(patientUid)
          .collection('items')
          .add({
        'title': 'New Pairing Request',
        'body': '$caregiverName sent you a pairing request ($relationship).',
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
      });

      await _db
          .collection('notifications')
          .doc(caregiverUid)
          .collection('items')
          .add({
        'title': 'Pairing Request Sent',
        'body': 'Connection request sent to $patientName ($relationship). Awaiting patient approval.',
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
      });
    } catch (e) {
      debugPrint('Error sending pairing notification: $e');
    }
  }

  /// Stream incoming pending caregiver requests for a patient
  Stream<List<Map<String, dynamic>>> getPendingRequestsStream(String patientUid) {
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

  /// Patient approves a caregiver request
  Future<void> approvePairingRequest(String requestId, Map<String, dynamic> requestData) async {
    final patientUid = requestData['patientUid']?.toString() ?? '';
    final patientName = requestData['patientName'] ?? 'Patient';
    final caregiverUid = requestData['caregiverUid']?.toString() ?? '';
    final caregiverName = requestData['caregiverName'] ?? 'Caregiver';
    final caregiverEmail = requestData['caregiverEmail'] ?? '';
    final relationship = requestData['relationship'] ?? 'Primary Caregiver';

    // Verify neither party has an existing active pairing before approving
    if (patientUid.isNotEmpty) {
      final existingPt = await _db
          .collection('pairings')
          .where('patientUid', isEqualTo: patientUid)
          .limit(1)
          .get();
      if (existingPt.docs.isNotEmpty) {
        throw Exception(
            'You are already paired with a caregiver. Please unlink the existing caregiver first before accepting a new request.');
      }
    }

    if (caregiverUid.isNotEmpty) {
      final existingCg = await _db
          .collection('pairings')
          .where('caregiverUid', isEqualTo: caregiverUid)
          .limit(1)
          .get();
      if (existingCg.docs.isNotEmpty) {
        throw Exception(
            'This caregiver is already paired with another patient.');
      }
    }

    // Resolve caregiver's real phone number
    String caregiverPhone = (requestData['caregiverPhone'] ?? '').toString().trim();
    if (caregiverPhone.contains('@')) caregiverPhone = '';
    if (caregiverPhone.isEmpty && caregiverUid.isNotEmpty) {
      try {
        final cgDoc = await _db.collection('users').doc(caregiverUid).get();
        final cgData = cgDoc.data();
        caregiverPhone = (cgData?['phone'] ?? cgData?['phoneNumber'] ?? '').toString().trim();
        if (caregiverPhone.contains('@')) caregiverPhone = '';
      } catch (_) {}
    }

    await _db.collection('pairing_requests').doc(requestId).update({
      'status': 'approved',
      'approvedAt': FieldValue.serverTimestamp(),
    });

    // 1. Add to active pairings collection
    final pairingDocRef = await _db.collection('pairings').add({
      'patientUid': patientUid,
      'patientName': patientName,
      'caregiverUid': caregiverUid,
      'caregiverName': caregiverName,
      'caregiverEmail': caregiverEmail,
      'caregiverPhone': caregiverPhone,
      'caregiverPhoto': requestData['caregiverPhoto'],
      'relationship': relationship,
      'role': 'Primary Caregiver',
      'status': 'active',
      'createdAt': FieldValue.serverTimestamp(),
      'lastActive': FieldValue.serverTimestamp(),
    });

    // 2. Mark pairing token as used if tokenId provided
    if (requestData['tokenId'] != null) {
      try {
        await _db.collection('pairing_tokens').doc(requestData['tokenId']).update({
          'isUsed': true,
          'usedByUid': caregiverUid,
          'usedAt': FieldValue.serverTimestamp(),
        });
      } catch (_) {}
    }

    // 3. Update patient's and caregiver's user records
    if (patientUid.isNotEmpty && caregiverUid.isNotEmpty) {
      try {
        await _db.collection('users').doc(patientUid).set({
          'linkedCaregiverUid': caregiverUid,
          'linkedCaregiverName': caregiverName,
          'pairingId': pairingDocRef.id,
          'updatedAt': FieldValue.serverTimestamp(),
        }, SetOptions(merge: true));

        await _db.collection('users').doc(caregiverUid).set({
          'linkedPatientUid': patientUid,
          'linkedPatientName': patientName,
          'pairingId': pairingDocRef.id,
          'updatedAt': FieldValue.serverTimestamp(),
        }, SetOptions(merge: true));

        await _db.collection('patients').doc(patientUid).set({
          'caregiverIds': [caregiverUid],
          'primaryCaregiverUid': caregiverUid,
          'updatedAt': FieldValue.serverTimestamp(),
        }, SetOptions(merge: true));
      } catch (_) {}

      // 4. Also register caregiver in contacts collection for SMS alerts
      try {
        await _db.collection('contacts').add({
          'patientUid': patientUid,
          'patientName': patientName,
          'name': caregiverName,
          'phone': caregiverPhone,
          'email': caregiverEmail,
          'relationship': relationship,
          'caregiverUid': caregiverUid,
          'isPrimary': true,
          'createdAt': FieldValue.serverTimestamp(),
        });
      } catch (_) {}

      // 5. Notify caregiver in their notifications system and update notification items
      try {
        await _db
            .collection('notifications')
            .doc(caregiverUid)
            .collection('items')
            .add({
          'title': 'Pairing Request Accepted',
          'body': '$patientName accepted your pairing request. You can now monitor medication and adherence.',
          'type': 'pairing_update',
          'isRead': false,
          'createdAt': FieldValue.serverTimestamp(),
        });

        // Sync status on any existing pairing_request notification items
        for (final uid in [patientUid, caregiverUid]) {
          final notifs = await _db
              .collection('notifications')
              .doc(uid)
              .collection('items')
              .where('requestId', isEqualTo: requestId)
              .get();
          for (final doc in notifs.docs) {
            await doc.reference.update({'status': 'approved', 'isRead': true});
          }
        }
      } catch (_) {}
    }
  }

  /// Patient rejects a caregiver request
  Future<void> rejectPairingRequest(String requestId, {String? caregiverUid, String? patientName, String? patientUid}) async {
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
          'body': '${patientName ?? 'The patient'} declined the pairing request.',
          'type': 'pairing_update',
          'isRead': false,
          'createdAt': FieldValue.serverTimestamp(),
        });
      } catch (_) {}
    }

    // Sync status on any existing pairing_request notification items
    final targetUids = <String>[if (patientUid != null && patientUid.isNotEmpty) patientUid, if (caregiverUid != null && caregiverUid.isNotEmpty) caregiverUid];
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
  Stream<List<Map<String, dynamic>>> getConnectedCaregiversStream(String patientUid) {
    if (patientUid.isEmpty) return Stream.value([]);
    return _db
        .collection('pairings')
        .where('patientUid', isEqualTo: patientUid)
        .snapshots()
        .asyncMap((snapshot) async {
      final list = <Map<String, dynamic>>[];
      for (final doc in snapshot.docs) {
        final data = doc.data();
        String phone = (data['caregiverPhone'] ?? data['phone'] ?? '').toString().trim();
        if (phone.contains('@')) phone = '';
        final cgUid = (data['caregiverUid'] ?? '').toString();
        if (phone.isEmpty && cgUid.isNotEmpty) {
          try {
            final cgDoc = await _db.collection('users').doc(cgUid).get();
            final cgData = cgDoc.data();
            phone = (cgData?['phone'] ?? cgData?['phoneNumber'] ?? '').toString().trim();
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
  Stream<List<Map<String, dynamic>>> getConnectedPatientsStream(String caregiverUid) {
    if (caregiverUid.isEmpty) return Stream.value([]);
    return _db
        .collection('pairings')
        .where('caregiverUid', isEqualTo: caregiverUid)
        .snapshots()
        .map((snapshot) {
      return snapshot.docs.map((doc) {
        return {
          'pairingId': doc.id,
          ...doc.data(),
        };
      }).toList();
    });
  }

  /// Look up active pairing for a patient
  Future<Map<String, dynamic>?> getActivePairingForPatient(String patientUid) async {
    if (patientUid.isEmpty) return null;
    try {
      final snap = await _db
          .collection('pairings')
          .where('patientUid', isEqualTo: patientUid)
          .limit(1)
          .get();
      if (snap.docs.isNotEmpty) {
        return {'pairingId': snap.docs.first.id, ...snap.docs.first.data()};
      }
    } catch (_) {}
    return null;
  }

  /// Look up active pairing for a caregiver
  Future<Map<String, dynamic>?> getActivePairingForCaregiver(String caregiverUid) async {
    if (caregiverUid.isEmpty) return null;
    try {
      final snap = await _db
          .collection('pairings')
          .where('caregiverUid', isEqualTo: caregiverUid)
          .limit(1)
          .get();
      if (snap.docs.isNotEmpty) {
        return {'pairingId': snap.docs.first.id, ...snap.docs.first.data()};
      }
    } catch (_) {}
    return null;
  }

  /// Unlink a pairing relationship, revoking former caregiver access while preserving patient records
  Future<void> unlinkPairing({
    required String pairingId,
    required String patientUid,
    required String caregiverUid,
  }) async {
    // 1. Delete pairing document
    if (pairingId.isNotEmpty) {
      try {
        await _db.collection('pairings').doc(pairingId).delete();
      } catch (e) {
        debugPrint('Notice deleting pairing doc: $e');
      }
    }

    // Also delete any other pairing docs linking these two users
    if (patientUid.isNotEmpty && caregiverUid.isNotEmpty) {
      try {
        final q = await _db
            .collection('pairings')
            .where('patientUid', isEqualTo: patientUid)
            .where('caregiverUid', isEqualTo: caregiverUid)
            .get();
        for (final doc in q.docs) {
          await doc.reference.delete();
        }
      } catch (_) {}
    }

    // 2. Clear patient user document and patients collection
    if (patientUid.isNotEmpty) {
      try {
        await _db.collection('users').doc(patientUid).update({
          'linkedCaregiverUid': FieldValue.delete(),
          'linkedCaregiverName': FieldValue.delete(),
          'pairingId': FieldValue.delete(),
          'updatedAt': FieldValue.serverTimestamp(),
        });
      } catch (_) {}

      try {
        await _db.collection('patients').doc(patientUid).update({
          'caregiverIds': [],
          'primaryCaregiverUid': FieldValue.delete(),
          'updatedAt': FieldValue.serverTimestamp(),
        });
      } catch (_) {}
    }

    // 3. Clear caregiver user document
    if (caregiverUid.isNotEmpty) {
      try {
        await _db.collection('users').doc(caregiverUid).update({
          'linkedPatientUid': FieldValue.delete(),
          'linkedPatientName': FieldValue.delete(),
          'pairingId': FieldValue.delete(),
          'updatedAt': FieldValue.serverTimestamp(),
        });
      } catch (_) {}
    }

    // 4. Mark pending requests as unlinked
    if (patientUid.isNotEmpty && caregiverUid.isNotEmpty) {
      try {
        final reqs = await _db
            .collection('pairing_requests')
            .where('patientUid', isEqualTo: patientUid)
            .where('caregiverUid', isEqualTo: caregiverUid)
            .get();
        for (final r in reqs.docs) {
          await r.reference.update({
            'status': 'unlinked',
            'unlinkedAt': FieldValue.serverTimestamp(),
          });
        }
      } catch (_) {}
    }

    // 5. Clean up contacts collection for this caregiver
    if (patientUid.isNotEmpty && caregiverUid.isNotEmpty) {
      try {
        final contacts = await _db
            .collection('contacts')
            .where('patientUid', isEqualTo: patientUid)
            .where('caregiverUid', isEqualTo: caregiverUid)
            .get();
        for (final c in contacts.docs) {
          await c.reference.delete();
        }
      } catch (_) {}
    }
  }

  /// Remove a connected pairing by pairingId (delegates to unlinkPairing)
  Future<void> removePairing(String pairingId) async {
    try {
      final doc = await _db.collection('pairings').doc(pairingId).get();
      if (doc.exists && doc.data() != null) {
        final data = doc.data()!;
        final pUid = (data['patientUid'] ?? '').toString();
        final cUid = (data['caregiverUid'] ?? '').toString();
        await unlinkPairing(pairingId: pairingId, patientUid: pUid, caregiverUid: cUid);
        return;
      }
    } catch (_) {}
    await _db.collection('pairings').doc(pairingId).delete();
  }

  /// Update caregiver role (Primary Caregiver vs Family Member)
  Future<void> updateCaregiverRole(String pairingId, String newRole) async {
    await _db.collection('pairings').doc(pairingId).update({
      'role': newRole,
      'updatedAt': FieldValue.serverTimestamp(),
    });
  }
}
