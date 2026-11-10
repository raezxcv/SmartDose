import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:smartdose/features/dashboard/screens/caregiver_dashboard_screen.dart';
import 'support/memory_firestore.dart';

final now = DateTime(2026, 10, 25, 12);

Map<String, Map<String, dynamic>> records() => {
      'users/patient-a': {'name': 'Patient A', 'deviceId': 'SD-0124'},
      for (var slot = 1; slot <= 10; slot++)
        'compartments/SD-0124_comp_$slot': {
          'patientUid': 'patient-a',
          'deviceId': 'SD-0124',
          'compartmentNumber': slot,
          'medicationName': '',
          'stockCount': 0,
        },
      for (var slot = 1; slot <= 10; slot++)
        'compartments/comp_$slot': {
          'patientUid': 'patient-a',
          'deviceId': 'OLD',
          'compartmentNumber': slot,
          'medicationName': 'Old medication',
          'stockCount': 1,
        },
    };

Map<String, dynamic> schedule(String name, DateTime start,
        {String device = 'SD-0124',
        String frequency = 'Daily',
        bool active = true}) =>
    {
      'patientUid': 'patient-a',
      'deviceId': device,
      'medicationName': name,
      'scheduledTime': Timestamp.fromDate(start),
      'frequency': frequency,
      'isActive': active,
      'dosage': 'Entered dose',
      'compCode': 'C1',
    };

Widget screen(MemoryFirestore db, {String? patient = 'patient-a'}) =>
    MaterialApp(
      home: Scaffold(
          body: CaregiverHomeTab(
        caregiverName: 'Caregiver A',
        caregiverInitials: 'CA',
        linkedPatient: patient == null ? null : {'patientName': 'Patient A'},
        patientUid: patient,
        unreadCount: 0,
        firestore: db,
        clock: () => now,
        loadTimeout: const Duration(seconds: 1),
        onGoToPatient: () {},
        onGoToInventory: () {},
        onGoToHistory: () {},
        onGoToProfile: () {},
        onGoToAlerts: () {},
      )),
    );

Future<void> settle(WidgetTester tester) async {
  for (var i = 0; i < 8; i++) {
    await tester.pump();
  }
}

void main() {
  testWidgets(
      'partial, failed, rejected and unknown outcomes are not mislabeled or counted taken',
      (tester) async {
    for (final outcome in <String?, String>{
      'partial': 'Partial',
      'failed': 'Failed',
      'rejected': 'Rejected',
      'unknown': 'Unknown',
      null: 'Unknown',
    }.entries) {
      final data = records();
      data['schedules/current'] =
          schedule('Current medication', DateTime(2026, 10, 1, 13));
      data['dispensingLogs/outcome'] = {
        'patientUid': 'patient-a',
        'deviceId': 'SD-0124',
        'medicationName': 'Current medication',
        'status': outcome.key,
        'timestamp': Timestamp.fromDate(now),
      };
      final db = MemoryFirestore(data);
      await tester.pumpWidget(screen(db));
      await settle(tester);
      expect(find.text(outcome.value), findsOneWidget);
      expect(find.text('0 of 1'), findsOneWidget);
      expect(find.textContaining('Dose missed'), findsNothing);
      expect(tester.takeException(), isNull);
      await tester.pumpWidget(const SizedBox.shrink());
      db.dispose();
    }
  });

  testWidgets(
      'caregiver overview uses current slots and actual recurring doses',
      (tester) async {
    tester.view.physicalSize = const Size(1000, 4500);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final data = records();
    data['schedules/current'] =
        schedule('Current medication', DateTime(2026, 10, 1, 13));
    data['schedules/inactive'] = schedule(
        'Inactive medication', DateTime(2026, 10, 1, 12, 1),
        active: false);
    data['schedules/weekly'] = schedule(
        'Monday medication', DateTime(2026, 10, 19, 12, 2),
        frequency: 'Weekly');
    data['schedules/future'] =
        schedule('Future medication', DateTime(2026, 10, 26, 12, 3));
    data['schedules/old'] =
        schedule('Old medication', DateTime(2026, 10, 1, 12, 4), device: 'OLD');
    data['dispensingLogs/unknown-time'] = {
      'patientUid': 'patient-a',
      'deviceId': 'SD-0124',
      'medicationName': 'Unclocked event',
      'status': 'taken',
      'timestamp': Timestamp.fromDate(now),
      'eventTimeKnown': false,
    };
    final db = MemoryFirestore(data)
      ..broadcastCollections
          .addAll(['schedules', 'dispensingLogs', 'compartments']);
    await tester.pumpWidget(screen(db));
    await settle(tester);
    expect(find.text('0 of 1'), findsOneWidget);
    expect(find.textContaining('Time unknown'), findsOneWidget);
    expect(find.text('Current medication'), findsWidgets);
    expect(find.text('Inactive medication'), findsNothing);
    expect(find.text('Monday medication'), findsNothing);
    expect(find.text('Future medication'), findsNothing);
    expect(find.text('Old medication'), findsNothing);
    expect(find.textContaining('compartments running low'), findsNothing);
    expect(
        db.queries.where((q) => q.path == 'compartments').every((q) =>
            q.filters['deviceId'] == 'SD-0124' &&
            q.filters['patientUid'] == 'patient-a'),
        isTrue);
    expect(db.listenCounts['schedules'], 1);
    expect(db.listenCounts['compartments'], 1);
    await tester.pump(const Duration(seconds: 2));
    expect(find.text('0 of 1'), findsOneWidget);
    expect(find.textContaining('Could not load'), findsNothing);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets('caregiver initial errors remain visible and Retry recovers',
      (tester) async {
    final db = MemoryFirestore(records())
      ..streamErrors['compartments'] = FirebaseException(
          plugin: 'cloud_firestore', code: 'permission-denied');
    await tester.pumpWidget(screen(db));
    await settle(tester);
    expect(find.textContaining('Could not load pill inventory.'), findsWidgets);
    db.streamErrors.clear();
    await tester.tap(find.text('Retry').first);
    await settle(tester);
    expect(find.textContaining('Could not load pill inventory.'), findsNothing);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets(
      'stalled profile stops loading and no patient never reads own inventory',
      (tester) async {
    final db = MemoryFirestore(records())
      ..silentCollections.add('users/patient-a');
    await tester.pumpWidget(screen(db));
    await settle(tester);
    await tester.pump(const Duration(seconds: 1));
    await tester.pump();
    expect(
        find.textContaining('Could not load patient details.'), findsOneWidget);
    await tester.pumpWidget(screen(db, patient: null));
    await settle(tester);
    expect(
        find.textContaining('Could not load patient details.'), findsNothing);
    expect(db.queries, isEmpty);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });
}
