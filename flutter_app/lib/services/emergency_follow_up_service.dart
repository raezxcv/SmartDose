import 'dart:async';

import 'package:cloud_firestore/cloud_firestore.dart';

/// Saves audit/notification details after the hardware outcome is already known.
/// These writes never submit or repeat a dispenser command.
class EmergencyFollowUpService {
  final FirebaseFirestore firestore;
  final Duration timeout;
  final void Function(Object error)? onError;

  EmergencyFollowUpService({
    required this.firestore,
    this.timeout = const Duration(seconds: 8),
    this.onError,
  });

  void recordOutcome(String commandId, String status) {
    _background(_saveOutcome(commandId, status));
  }

  void confirmed({
    required String commandId,
    required String patientUid,
    required String patientName,
    required String deviceId,
    String? caregiverName,
  }) {
    _background(Future.wait([
      _saveOutcome(commandId, 'completed'),
      _queueAlerts(commandId, patientUid, patientName, deviceId, caregiverName),
    ]));
  }

  void _background<T>(Future<T> operation) {
    unawaited(
        operation.then<void>((_) {}, onError: (Object error, StackTrace _) {
      try {
        onError?.call(error);
      } catch (_) {
        // A disposed notification listener must not create an unhandled future.
      }
    }));
  }

  Future<void> _saveOutcome(String commandId, String status) =>
      firestore.collection('emergencyRequests').doc(commandId).update({
        'status': status,
        'updatedAt': FieldValue.serverTimestamp()
      }).timeout(timeout);

  Future<void> _queueAlerts(String commandId, String patientUid,
      String patientName, String deviceId, String? caregiverName) async {
    final access = await firestore
        .collection('patientHardwareAccess')
        .doc(patientUid)
        .get(const GetOptions(source: Source.server))
        .timeout(timeout);
    final rawCaregivers = access.data()?['caregiverUids'];
    final caregivers = rawCaregivers is List
        ? rawCaregivers
            .whereType<String>()
            .where((uid) => uid != patientUid)
            .toSet()
        : <String>{};
    final contacts = await firestore
        .collection('contacts')
        .where('patientUid', isEqualTo: patientUid)
        .get(const GetOptions(source: Source.server))
        .timeout(timeout);
    final suffix = caregiverName == null ? '' : ', requested by $caregiverName';
    final writes = <Future<void>>[];
    for (final contact in contacts.docs) {
      final caregiverUid = contact.data()['caregiverUid'];
      if (caregiverUid is! String || !caregivers.contains(caregiverUid)) {
        continue;
      }
      final phone = (contact.data()['phone'] as String? ?? '').trim();
      if (phone.isEmpty) continue;
      // Keep one record identity for this command and contact.
      writes.add(firestore
          .collection('sms_queue')
          .doc('emergency_${commandId}_${contact.id}')
          .set({
        'patientUid': patientUid,
        'patientName': patientName,
        'deviceId': deviceId,
        'to': phone,
        'contactName': contact.data()['name'] as String? ?? 'Contact',
        'message':
            'EMERGENCY ALERT: SmartDose confirmed an emergency dose dispense for $patientName$suffix.',
        'status': 'pending',
        'triggeredBy':
            caregiverName == null ? 'emergency' : 'caregiver_emergency',
        'createdAt': FieldValue.serverTimestamp(),
      }).timeout(timeout));
    }
    if (caregiverName != null) {
      writes.add(firestore
          .collection('notifications')
          .doc(patientUid)
          .collection('items')
          .doc('emergency_$commandId')
          .set({
        'title': 'Emergency dose confirmed by dispenser',
        'body':
            '$caregiverName requested an emergency dose and the ESP32 confirmed the dispense.',
        'type': 'emergency',
        'isRead': false,
        'createdAt': FieldValue.serverTimestamp(),
      }).timeout(timeout));
    }
    await Future.wait(writes);
  }
}
