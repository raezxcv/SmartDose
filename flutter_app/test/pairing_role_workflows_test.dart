// Test doubles implement Firebase's annotated interfaces.
// ignore_for_file: subtype_of_sealed_class
import 'dart:async';

import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:smartdose/features/pairing/screens/connection_requests_screen.dart';
import 'package:smartdose/features/pairing/screens/emergency_contacts_screen.dart';
import 'package:smartdose/features/pairing/services/pairing_service.dart';
import 'package:smartdose/shared/widgets/smartdose_loading.dart';
import 'support/memory_firestore.dart';

Future<void> flush(WidgetTester tester) async {
  await tester.pump();
  await tester.pump();
  await tester.pump();
}

Widget _contacts(_Store db, _Pairing service,
        {bool caregiver = false, String? patient}) =>
    MaterialApp(
        home: EmergencyContactsScreen(
      firestore: db,
      pairingService: service,
      isCaregiver: caregiver,
      patientUid: patient,
      currentUserUid: () => caregiver ? 'caregiver-a' : 'patient-a',
      loadTimeout: const Duration(seconds: 1),
    ));

void main() {
  testWidgets('patient contacts query only that patient and remain read only',
      (tester) async {
    final db = _Store({
      'contacts/a': {
        'patientUid': 'patient-a',
        'name': 'Trusted Contact',
        'phone': '+639000000001'
      },
      'contacts/b': {
        'patientUid': 'patient-b',
        'name': 'Foreign Contact',
        'phone': '+639000000005'
      },
    });
    await tester.pumpWidget(_contacts(db, _Pairing()));
    await flush(tester);
    expect(find.text('Trusted Contact'), findsOneWidget);
    expect(find.text('Foreign Contact'), findsNothing);
    expect(find.text('+ Add New'), findsNothing);
    expect(db.queries.single.filters, {'patientUid': 'patient-a'});
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets('caregiver contacts use the linked patient and never own uid',
      (tester) async {
    final db = _Store({
      'contacts/a': {
        'patientUid': 'patient-a',
        'name': 'Patient Contact',
        'phone': '+639000000001'
      },
    });
    await tester.pumpWidget(
        _contacts(db, _Pairing(), caregiver: true, patient: 'patient-a'));
    await flush(tester);
    expect(find.text('Patient Contact'), findsOneWidget);
    expect(find.text('+ Add New'), findsOneWidget);
    expect(db.queries.single.filters, {'patientUid': 'patient-a'});
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets(
      'caregiver sees the linked patient and the saved SOS recipient once',
      (tester) async {
    tester.view.physicalSize = const Size(360, 800);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final db = _Store({
      'contacts/linked': {
        'patientUid': 'patient-a',
        'caregiverUid': 'caregiver-a',
        'name': 'Sam Caregiver',
        'phone': '+639000000002',
        'isPrimary': true,
      },
    });
    final service = _Pairing()
      ..caregivers = [
        {
          'patientUid': 'patient-a',
          'patientName': 'Alex Patient',
          'caregiverUid': 'caregiver-a',
          'caregiverName': 'Sam Caregiver',
          'caregiverPhone': '+639000000004',
          'status': 'active',
        }
      ];
    await tester.pumpWidget(
        _contacts(db, service, caregiver: true, patient: 'patient-a'));
    await flush(tester);
    expect(find.text('Patient: Alex Patient'), findsOneWidget);
    expect(find.text('YOUR SOS NUMBER'), findsOneWidget);
    expect(find.text('+639000000002'), findsOneWidget);
    expect(find.text('+639000000004'), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets('patient sees the saved caregiver as the SOS contact',
      (tester) async {
    final db = _Store({
      'contacts/linked': {
        'patientUid': 'patient-a',
        'caregiverUid': 'caregiver-a',
        'name': 'Sam Caregiver',
        'phone': '+639000000002',
        'isPrimary': true
      },
    });
    final service = _Pairing()
      ..caregivers = [
        {
          'patientUid': 'patient-a',
          'patientName': 'Alex Patient',
          'caregiverUid': 'caregiver-a',
          'caregiverName': 'Sam Caregiver',
          'caregiverPhone': '+639000000004',
          'status': 'active',
        }
      ];
    await tester.pumpWidget(_contacts(db, service));
    await flush(tester);
    expect(find.text('PRIMARY SOS CONTACT'), findsOneWidget);
    expect(find.text('+639000000002'), findsOneWidget);
    expect(find.text('+639000000004'), findsNothing);
    expect(find.text('YOUR SOS NUMBER'), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets('an invalid saved SOS number is shown as needing correction',
      (tester) async {
    final db = _Store({
      'contacts/linked': {
        'patientUid': 'patient-a',
        'caregiverUid': 'caregiver-a',
        'name': 'Sam Caregiver',
        'phone': 'not-a-phone',
        'isPrimary': true
      },
    });
    final service = _Pairing()
      ..caregivers = [
        {
          'patientUid': 'patient-a',
          'patientName': 'Alex Patient',
          'caregiverUid': 'caregiver-a',
          'caregiverName': 'Sam Caregiver',
          'status': 'active',
        }
      ];
    await tester.pumpWidget(
        _contacts(db, service, caregiver: true, patient: 'patient-a'));
    await flush(tester);
    expect(
        find.text(
            'Invalid SOS number. Edit this contact before sending alerts.'),
        findsOneWidget);
    expect(find.byTooltip('Send Test SMS'), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets(
      'editing the linked SOS number updates the patient contact used by hardware',
      (tester) async {
    final db = MemoryFirestore({
      'contacts/linked': {
        'patientUid': 'patient-a',
        'caregiverUid': 'caregiver-a',
        'name': 'Sam Caregiver',
        'phone': '+639000000002',
        'isPrimary': true
      },
    });
    final service = _Pairing()
      ..caregivers = [
        {
          'patientUid': 'patient-a',
          'patientName': 'Alex Patient',
          'caregiverUid': 'caregiver-a',
          'caregiverName': 'Sam Caregiver',
          'caregiverPhone': '+639000000004',
          'status': 'active',
        }
      ];
    await tester.pumpWidget(MaterialApp(
        home: EmergencyContactsScreen(
      firestore: db,
      pairingService: service,
      isCaregiver: true,
      patientUid: 'patient-a',
      currentUserUid: () => 'caregiver-a',
    )));
    await flush(tester);
    await tester.tap(find.byTooltip('Edit SOS contact'));
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(TextField).at(1), 'invalid-number');
    await tester.ensureVisible(find.text('Update Contact'));
    await tester.tap(find.text('Update Contact'));
    await tester.pump();
    expect(find.textContaining('Enter a valid phone number'), findsOneWidget);
    expect(db.documents['contacts/linked']!['phone'], '+639000000002');
    await tester.enterText(find.byType(TextField).at(1), '+639000000003');
    await tester.ensureVisible(find.text('Update Contact'));
    await tester.tap(find.text('Update Contact'));
    await tester.pumpAndSettle();
    expect(db.documents['contacts/linked']!['phone'], '+639000000003');
    expect(db.documents['contacts/linked']!['patientUid'], 'patient-a');
    expect(db.documents['contacts/linked']!['isPrimary'], true);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets(
      'a linked caregiver without a saved SOS contact is not shown as notified',
      (tester) async {
    final db = _Store({});
    final service = _Pairing()
      ..caregivers = [
        {
          'patientUid': 'patient-a',
          'patientName': 'Alex Patient',
          'caregiverUid': 'caregiver-a',
          'caregiverName': 'Sam Caregiver',
          'caregiverPhone': '+639000000002',
          'status': 'active',
        }
      ];
    await tester.pumpWidget(
        _contacts(db, service, caregiver: true, patient: 'patient-a'));
    await flush(tester);
    expect(find.text('SOS contact not configured'), findsOneWidget);
    expect(find.text('YOUR SOS NUMBER'), findsNothing);
    expect(find.text('+639000000002'), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets('unpaired caregiver cannot read or add own patient contacts',
      (tester) async {
    final db = _Store({});
    final service = _Pairing();
    await tester.pumpWidget(_contacts(db, service, caregiver: true));
    await flush(tester);
    expect(find.text('Connect to a patient first to view emergency contacts.'),
        findsOneWidget);
    expect(db.queries, isEmpty);
    expect(service.caregiverLoads, 0);
    expect(find.text('+ Add New'), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets(
      'denied contacts show Retry and recover instead of fake empty list',
      (tester) async {
    final db = _Store({})..failContacts = true;
    await tester.pumpWidget(_contacts(db, _Pairing()));
    await flush(tester);
    expect(find.textContaining('Could not load emergency contacts'),
        findsOneWidget);
    db.failContacts = false;
    await tester.tap(find.text('Retry'));
    await flush(tester);
    expect(
        find.textContaining('Could not load emergency contacts'), findsNothing);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets('silent contact load reaches a retryable error', (tester) async {
    final db = _Store({})..silentContacts = true;
    await tester.pumpWidget(_contacts(db, _Pairing()));
    await flush(tester);
    await tester.pump(const Duration(seconds: 1));
    await tester.pump();
    expect(find.textContaining('Could not load emergency contacts'),
        findsOneWidget);
    expect(find.byType(CircularProgressIndicator), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets('patient connection request failures are visible and retryable',
      (tester) async {
    final service = _Pairing()..requestsError = true;
    await tester.pumpWidget(MaterialApp(
        home: ConnectionRequestsScreen(
      pairingService: service,
      currentUserUid: () => 'patient-a',
      loadTimeout: const Duration(seconds: 1),
    )));
    await flush(tester);
    expect(find.textContaining('Could not load connection requests'),
        findsOneWidget);
    expect(find.text('No Pending Requests'), findsNothing);
    service.requestsError = false;
    await tester.tap(find.text('Retry'));
    await flush(tester);
    expect(find.text('No Pending Requests'), findsOneWidget);
    expect(service.requestLoads, 2);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('silent connection request load has an initial deadline',
      (tester) async {
    final service = _Pairing()..silentRequests = true;
    await tester.pumpWidget(MaterialApp(
        home: ConnectionRequestsScreen(
      pairingService: service,
      currentUserUid: () => 'patient-a',
      loadTimeout: const Duration(seconds: 1),
    )));
    await flush(tester);
    expect(find.byType(SmartDoseLoading), findsOneWidget);
    await tester.pump(const Duration(seconds: 1));
    await tester.pump();
    expect(find.textContaining('Could not load connection requests'),
        findsOneWidget);
    expect(find.byType(SmartDoseLoading), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
    unawaited(service.silentController.close());
    await flush(tester);
  });

  testWidgets(
      'patient approval disables both actions without restarting request stream',
      (tester) async {
    final service = _Pairing()
      ..requests = [
        {
          'requestId': 'request-a',
          'caregiverName': 'Caregiver',
          'caregiverEmail': 'caregiver@example.invalid'
        }
      ]
      ..approval = Completer<void>();
    await tester.pumpWidget(MaterialApp(
        home: ConnectionRequestsScreen(
      pairingService: service,
      currentUserUid: () => 'patient-a',
    )));
    await flush(tester);
    await tester.tap(find.text('Approve'));
    await tester.pump();
    expect(service.approvals, 1);
    expect(
        tester
            .widget<ElevatedButton>(
                find.widgetWithText(ElevatedButton, 'Approve'))
            .onPressed,
        isNull);
    expect(
        tester
            .widget<OutlinedButton>(
                find.widgetWithText(OutlinedButton, 'Decline'))
            .onPressed,
        isNull);
    expect(service.requestLoads, 1);
    service.approval!.completeError(StateError('retryable failure'));
    await flush(tester);
    expect(find.textContaining('Error approving request'), findsOneWidget);
    expect(
        tester
            .widget<ElevatedButton>(
                find.widgetWithText(ElevatedButton, 'Approve'))
            .onPressed,
        isNotNull);
    expect(service.requestLoads, 1);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  test(
      'active patient/caregiver lookups skip earlier disconnected relationships',
      () async {
    final db = _Store({
      'pairings/old': {
        'patientUid': 'patient-a',
        'caregiverUid': 'caregiver-a',
        'status': 'inactive'
      },
      'pairings/current': {
        'patientUid': 'patient-a',
        'caregiverUid': 'caregiver-a',
        'status': 'active',
        'caregiverPhone': '+639000000001'
      },
    });
    final service = PairingService(firestore: db);
    expect(
        (await service.getActivePairingForPatient('patient-a'))?['pairingId'],
        'current');
    expect(
        (await service
            .getActivePairingForCaregiver('caregiver-a'))?['pairingId'],
        'current');
    expect(
        (await service.getConnectedPatientsStream('caregiver-a').first)
            .map((e) => e['pairingId']),
        ['current']);
    expect(
        (await service.getConnectedCaregiversStream('patient-a').first)
            .map((e) => e['pairingId']),
        ['current']);
    db.dispose();
  });

  test('disconnected relationships do not count as an active linked account',
      () async {
    final db = _Store({
      'pairings/old': {
        'patientUid': 'patient-a',
        'caregiverUid': 'caregiver-a',
        'status': 'inactive'
      }
    });
    final service = PairingService(firestore: db);
    expect(await service.getActivePairingForPatient('patient-a'), isNull);
    expect(await service.getActivePairingForCaregiver('caregiver-a'), isNull);
    expect(
        await service.getConnectedPatientsStream('caregiver-a').first, isEmpty);
    expect(
        await service.getConnectedCaregiversStream('patient-a').first, isEmpty);
    db.dispose();
  });
}

class _Pairing extends PairingService {
  int caregiverLoads = 0;
  int requestLoads = 0;
  int approvals = 0;
  bool requestsError = false;
  bool silentRequests = false;
  List<Map<String, dynamic>> requests = [];
  List<Map<String, dynamic>> caregivers = [];
  Completer<void>? approval;
  final silentController = StreamController<List<Map<String, dynamic>>>();

  @override
  Stream<List<Map<String, dynamic>>> getConnectedCaregiversStream(
      String patientUid) {
    caregiverLoads++;
    return Stream.value(caregivers);
  }

  @override
  Stream<List<Map<String, dynamic>>> getPendingRequestsStream(
      String patientUid) {
    requestLoads++;
    if (silentRequests) return silentController.stream;
    if (requestsError) return Stream.error(StateError('denied'));
    return Stream.value(requests);
  }

  @override
  Future<void> approvePairingRequest(
      String requestId, Map<String, dynamic> data) {
    approvals++;
    return approval?.future ?? Future.value();
  }
}

class _Store implements FirebaseFirestore {
  final Map<String, Map<String, dynamic>> documents;
  final List<_Query> queries = [];
  final List<StreamController<QuerySnapshot<Map<String, dynamic>>>>
      controllers = [];
  bool failContacts = false;
  bool silentContacts = false;
  _Store(this.documents);
  void dispose() {
    for (final controller in controllers) {
      unawaited(controller.close());
    }
  }

  @override
  dynamic noSuchMethod(Invocation i) {
    if (i.memberName == #collection) {
      return _Query(this, i.positionalArguments.first as String);
    }
    return super.noSuchMethod(i);
  }
}

class _Query implements CollectionReference<Map<String, dynamic>> {
  final _Store db;
  @override
  final String path;
  final Map<String, dynamic> filters;
  _Query(this.db, this.path, [this.filters = const {}]);
  QuerySnapshot<Map<String, dynamic>> result() => _Snapshot(db.documents.entries
      .where((e) =>
          e.key.startsWith('$path/') &&
          !e.key.substring(path.length + 1).contains('/') &&
          filters.entries.every((f) => e.value[f.key] == f.value))
      .map((e) => _Document(e.key.split('/').last, e.value))
      .toList());
  @override
  dynamic noSuchMethod(Invocation i) {
    if (i.memberName == #where) {
      return _Query(db, path, {
        ...filters,
        i.positionalArguments.first as String: i.namedArguments[#isEqualTo]
      });
    }
    if (i.memberName == #get) {
      return Future<QuerySnapshot<Map<String, dynamic>>>.value(result());
    }
    if (i.memberName == #snapshots) {
      db.queries.add(this);
      if (path == 'contacts' && db.failContacts) {
        return Stream<QuerySnapshot<Map<String, dynamic>>>.error(
            FirebaseException(
                plugin: 'cloud_firestore', code: 'permission-denied'));
      }
      if (path == 'contacts' && db.silentContacts) {
        final controller =
            StreamController<QuerySnapshot<Map<String, dynamic>>>();
        db.controllers.add(controller);
        return controller.stream;
      }
      return Stream<QuerySnapshot<Map<String, dynamic>>>.value(result());
    }
    return super.noSuchMethod(i);
  }
}

class _Snapshot implements QuerySnapshot<Map<String, dynamic>> {
  final List<QueryDocumentSnapshot<Map<String, dynamic>>> _docs;
  _Snapshot(this._docs);
  @override
  dynamic noSuchMethod(Invocation i) =>
      i.memberName == #docs ? _docs : super.noSuchMethod(i);
}

class _Document implements QueryDocumentSnapshot<Map<String, dynamic>> {
  @override
  final String id;
  final Map<String, dynamic> values;
  _Document(this.id, this.values);
  @override
  Map<String, dynamic> data() => values;
  @override
  dynamic noSuchMethod(Invocation i) => super.noSuchMethod(i);
}
