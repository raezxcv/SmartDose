import 'dart:convert';

import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:firebase_auth/firebase_auth.dart';
import 'package:http/http.dart' as http;

typedef PatientAccessReader = Future<Map<String, dynamic>?> Function(
    String uid);
typedef PatientCaregiverWriter = Future<void> Function(
    String patientUid, List<String> caregivers);
typedef PatientDeviceReader = Future<String?> Function(String patientUid);

/// Patient approval grants the linked caregiver access in both databases.
/// Device identity and patient ownership are never changed here.
class CaregiverAccessService {
  final PatientAccessReader _readAccess;
  final PatientCaregiverWriter _writeCaregivers;
  final PatientDeviceReader _readPatientDevice;
  final String? Function() _currentUid;
  final Future<String?> Function(bool) _getIdToken;
  final http.Client _client;
  final String _databaseUrl;

  CaregiverAccessService({
    FirebaseFirestore? firestore,
    PatientAccessReader? readAccess,
    PatientCaregiverWriter? writeCaregivers,
    PatientDeviceReader? readPatientDevice,
    String? Function()? currentUid,
    Future<String?> Function(bool)? getIdToken,
    http.Client? client,
    String databaseUrl =
        'https://smart-pill-dispenser-baa02-default-rtdb.firebaseio.com',
  })  : _readAccess = readAccess ??
            ((uid) async => (await (firestore ?? FirebaseFirestore.instance)
                    .collection('patientHardwareAccess')
                    .doc(uid)
                    .get(const GetOptions(source: Source.server)))
                .data()),
        _writeCaregivers = writeCaregivers ??
            ((uid, caregivers) => (firestore ?? FirebaseFirestore.instance)
                    .collection('patientHardwareAccess')
                    .doc(uid)
                    .update({
                  'caregiverUids': caregivers,
                  'updatedAt': FieldValue.serverTimestamp(),
                })),
        _readPatientDevice = readPatientDevice ??
            ((uid) async => (await (firestore ?? FirebaseFirestore.instance)
                    .collection('users')
                    .doc(uid)
                    .get(const GetOptions(source: Source.server)))
                .data()?['deviceId']
                ?.toString()),
        _currentUid =
            currentUid ?? (() => FirebaseAuth.instance.currentUser?.uid),
        _getIdToken = getIdToken ??
            ((refresh) async =>
                FirebaseAuth.instance.currentUser?.getIdToken(refresh)),
        _client = client ?? http.Client(),
        _databaseUrl = databaseUrl;

  Future<void> grantForPatient({
    required String patientUid,
    required String caregiverUid,
  }) async {
    _requirePatient(patientUid);
    if (caregiverUid.isEmpty || caregiverUid == patientUid) {
      throw StateError('Choose the caregiver you want to connect.');
    }
    await _setForPatient(patientUid, [caregiverUid]);
  }

  Future<void> _setForPatient(
      String patientUid, List<String> caregivers) async {
    final access = await _assignmentForPatient(patientUid);
    if (access == null) return; // Pairing can precede connecting a dispenser.
    final deviceId = _deviceId(access);
    await _writeCaregivers(patientUid, caregivers);
    await _writeRealtime(deviceId,
        caregivers.isEmpty ? null : {for (final uid in caregivers) uid: true});
  }

  /// Revoke hardware access first. A failed operation remains retryable and
  /// must not be followed by deleting the pairing relationship.
  Future<void> revokeForPatient({
    required String patientUid,
    required String caregiverUid,
  }) async {
    final caller = _currentUid();
    if (patientUid.isEmpty ||
        caregiverUid.isEmpty ||
        (caller != patientUid && caller != caregiverUid)) {
      throw StateError(
          'Sign in as the connected patient or caregiver to unlink.');
    }
    final access = await _assignmentForPatient(patientUid);
    if (access == null) return;
    final deviceId = _deviceId(access);
    final caregivers = List<String>.from(access['caregiverUids'] ?? const []);
    await _writeRealtime(deviceId, null, caregiverUid: caregiverUid);
    await _writeCaregivers(
        patientUid, caregivers.where((uid) => uid != caregiverUid).toList());
  }

  void _requirePatient(String patientUid) {
    if (patientUid.isEmpty || _currentUid() != patientUid) {
      throw StateError('The patient must approve the caregiver connection.');
    }
  }

  Future<Map<String, dynamic>?> _assignmentForPatient(String uid) async {
    final access = await _readAccess(uid);
    if (access == null && (await _readPatientDevice(uid) ?? '').isNotEmpty) {
      throw StateError(
          'The dispenser connection is incomplete. Reconnect it before changing caregiver access.');
    }
    return access;
  }

  String _deviceId(Map<String, dynamic> access) {
    final id = access['deviceId']?.toString() ?? '';
    if (!RegExp(r'^[A-Z0-9_-]+$').hasMatch(id)) {
      throw StateError('Reconnect the patient\'s SmartDose dispenser first.');
    }
    return id;
  }

  Future<void> _writeRealtime(String deviceId, Object? value,
      {String? caregiverUid}) async {
    final leaf =
        caregiverUid == null ? '' : '/${Uri.encodeComponent(caregiverUid)}';
    final uri = Uri.parse(
        '$_databaseUrl/hardware/$deviceId/access/caregiverUids$leaf.json');
    for (var attempt = 0; attempt < 2; attempt++) {
      final token = await _getIdToken(attempt > 0);
      if (token == null || token.isEmpty) {
        throw StateError('Sign in again to update the caregiver connection.');
      }
      final response = await _client
          .put(
            uri.replace(queryParameters: {'auth': token}),
            headers: {'Content-Type': 'application/json'},
            body: jsonEncode(value),
          )
          .timeout(const Duration(seconds: 10));
      if (response.statusCode == 401 && attempt == 0) continue;
      if (response.statusCode < 200 || response.statusCode >= 300) {
        throw StateError(
            'Could not update caregiver access. Check your connection and try again.');
      }
      return;
    }
  }
}
