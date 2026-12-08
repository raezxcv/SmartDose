// ignore_for_file: subtype_of_sealed_class

import 'dart:async';
import 'dart:convert';

import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:intl/intl.dart';
import 'package:smartdose/features/dashboard/screens/meds_tab.dart';
import 'package:smartdose/services/hardware_service.dart';
import 'package:smartdose/shared/widgets/smartdose_loading.dart';

Widget _medicationScreen(_MemoryFirestore db,
        {String? patientUid = 'patient-a',
        String section = 'inventory',
        bool isCaregiver = true,
        HardwareService? hardwareService,
        DateTime Function()? now}) =>
    MaterialApp(
      home: Scaffold(
        body: PatientMedsTab(
          firestore: db,
          currentUserUid: () => isCaregiver ? 'caregiver-a' : 'patient-a',
          isCaregiver: isCaregiver,
          patientUid: patientUid,
          initialSection: section,
          loadTimeout: const Duration(seconds: 1),
          hardwareService: hardwareService,
          now: now,
        ),
      ),
    );

Map<String, Map<String, dynamic>> emptyDevice() => {
      'users/patient-a': {'deviceId': 'SD-0124'},
      'devices/SD-0124': {
        'patientUid': 'patient-a',
        'isOnline': true,
        'lastHeartbeat': Timestamp.fromDate(DateTime.now()),
        'autoDispensePaused': false,
      },
      for (var slot = 1; slot <= 10; slot++)
        'compartments/SD-0124_comp_$slot': {
          'deviceId': 'SD-0124',
          'patientUid': 'patient-a',
          'compartmentNumber': slot,
          'medicationName': '',
          'dosage': '',
          'stockCount': 0,
          'maxCapacity': 30,
        },
    };

Future<void> settleData(WidgetTester tester) async {
  await tester.pump();
  await tester.pump();
  await tester.pump();
}

void main() {
  Map<String, dynamic> standbyDevice({
    bool known = true,
    bool active = false,
    bool safetyHold = false,
    bool requested = false,
    String requestId = 'wake-1',
    String espId = 'wake-1',
    DateTime? standbySeen,
    String version = 'v3.4.38',
  }) => {
    'patientUid': 'patient-a',
    'isOnline': true,
    'lastHeartbeat': Timestamp.fromDate(DateTime.now()),
    'firmwareVersion': version,
    'autoDispensePaused': safetyHold,
    'standbyEspCapable': true,
    'standbyEspStateKnown': known,
    'standbyEspActive': active,
    'standbyEspRequestId': espId,
    'standbyEspLastSeen': Timestamp.fromDate(standbySeen ?? DateTime.now()),
    'standbyRequested': requested,
    'standbyRequestId': requestId,
  };

  testWidgets('past one-time schedule with renamed medication requires review without changing records', (tester) async {
    final docs = emptyDevice();
    docs['compartments/SD-0124_comp_6']!['medicationName'] = 'Carvedilol';
    docs['compartments/SD-0124_comp_6']!['dosage'] = '1 tablet';
    final original = DateTime.now().subtract(const Duration(days: 3));
    docs['schedules/previous-once'] = {
      'patientUid': 'patient-a', 'deviceId': 'SD-0124',
      'medicationName': 'Old name', 'dosage': '1 tablet',
      'compCode': 'C6', 'frequency': 'Once', 'isActive': true,
      'scheduledTime': Timestamp.fromDate(original),
    };
    final db = _MemoryFirestore(docs);
    await tester.pumpWidget(_medicationScreen(db, section: 'schedule'));
    await settleData(tester);
    expect(find.text('Schedule for C6 needs review'), findsOneWidget);
    expect(find.textContaining('does not match Pill Inventory'), findsOneWidget);
    expect(find.textContaining('one-time schedule has passed'), findsOneWidget);
    expect(db.writes, isEmpty);

    await tester.ensureVisible(find.text('Review schedule'));
    await tester.tap(find.text('Review schedule'));
    await tester.pumpAndSettle();
    expect(find.textContaining(DateFormat.yMMMd().format(original)), findsOneWidget);
    await tester.ensureVisible(find.text('Update Schedule'));
    await tester.tap(find.text('Update Schedule'));
    await tester.pumpAndSettle();
    expect(find.text(DateFormat.yMMMd().format(original)), findsOneWidget);
    expect(db.writes, isEmpty);
    await tester.tap(find.text('Confirm & Save'));
    await tester.pumpAndSettle();
    final saved = db.documents['schedules/previous-once']!;
    final savedDate = (saved['scheduledTime'] as Timestamp).toDate();
    expect(DateTime(savedDate.year, savedDate.month, savedDate.day),
        DateTime(original.year, original.month, original.day));
    expect(saved['medicationName'], 'Carvedilol');
    expect(db.writes, ['schedules/previous-once']);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets('matching daily schedule does not show a mismatch warning', (tester) async {
    final docs = emptyDevice();
    docs['compartments/SD-0124_comp_6']!['medicationName'] = 'Carvedilol';
    docs['compartments/SD-0124_comp_6']!['dosage'] = '1 tablet';
    docs['schedules/daily'] = {
      'patientUid': 'patient-a', 'deviceId': 'SD-0124',
      'medicationName': 'Carvedilol', 'dosage': '1 tablet',
      'compCode': 'C6', 'frequency': 'Daily', 'isActive': true,
      'scheduledTime': Timestamp.fromDate(DateTime.now()),
    };
    final db = _MemoryFirestore(docs);
    await tester.pumpWidget(_medicationScreen(db, section: 'schedule'));
    await settleData(tester);
    expect(find.text('Schedule for C6 needs review'), findsNothing);
    expect(db.writes, isEmpty);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets('patient sees mismatch but cannot edit a schedule', (tester) async {
    final docs = emptyDevice();
    docs['compartments/SD-0124_comp_6']!['medicationName'] = 'Carvedilol';
    docs['compartments/SD-0124_comp_6']!['dosage'] = '1 tablet';
    docs['schedules/daily'] = {
      'patientUid': 'patient-a', 'deviceId': 'SD-0124',
      'medicationName': 'Old name', 'dosage': '1 tablet',
      'compCode': 'C6', 'frequency': 'Daily', 'isActive': true,
      'scheduledTime': Timestamp.fromDate(DateTime.now()),
    };
    final db = _MemoryFirestore(docs);
    await tester.pumpWidget(_medicationScreen(db, section: 'schedule',
        patientUid: null, isCaregiver: false));
    await settleData(tester);
    expect(find.text('Schedule for C6 needs review'), findsOneWidget);
    expect(find.text('Review schedule'), findsNothing);
    expect(db.writes, isEmpty);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets('review cannot silently switch an unavailable compartment', (tester) async {
    final docs = emptyDevice();
    docs['compartments/SD-0124_comp_1']!['medicationName'] = 'Different medicine';
    docs['compartments/SD-0124_comp_1']!['dosage'] = '1 tablet';
    docs['schedules/daily'] = {
      'patientUid': 'patient-a', 'deviceId': 'SD-0124',
      'medicationName': 'Carvedilol', 'dosage': '1 tablet',
      'compCode': 'C6', 'frequency': 'Daily', 'isActive': true,
      'scheduledTime': Timestamp.fromDate(DateTime.now()),
    };
    final db = _MemoryFirestore(docs);
    await tester.pumpWidget(_medicationScreen(db, section: 'schedule'));
    await settleData(tester);
    await tester.ensureVisible(find.text('Review schedule'));
    await tester.tap(find.text('Review schedule'));
    await tester.pumpAndSettle();
    expect(find.textContaining('scheduled compartment is unavailable'), findsOneWidget);
    expect(find.text('Confirm & Save'), findsNothing);
    expect(db.writes, isEmpty);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets('missing inventory dosage cannot silently become one tablet', (tester) async {
    final docs = emptyDevice();
    docs['compartments/SD-0124_comp_6']!['medicationName'] = 'Carvedilol';
    docs['compartments/SD-0124_comp_6']!.remove('dosage');
    final db = _MemoryFirestore(docs);
    await tester.pumpWidget(_medicationScreen(db, section: 'schedule'));
    await settleData(tester);
    await tester.tap(find.text('Schedule medication'));
    await tester.pumpAndSettle();
    expect(find.text('Inventory Setup Needed'), findsOneWidget);
    expect(find.textContaining('1 tablet'), findsNothing);
    expect(db.writes, isEmpty);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets('inventory change while confirming cannot save a stale schedule', (tester) async {
    final docs = emptyDevice();
    docs['compartments/SD-0124_comp_6']!['medicationName'] = 'Carvedilol';
    docs['compartments/SD-0124_comp_6']!['dosage'] = '1 tablet';
    final db = _MemoryFirestore(docs);
    await tester.pumpWidget(_medicationScreen(db, section: 'schedule'));
    await settleData(tester);
    await tester.tap(find.text('Schedule medication'));
    await tester.pumpAndSettle();
    await tester.ensureVisible(find.text('Save Schedule'));
    await tester.tap(find.text('Save Schedule'));
    await tester.pumpAndSettle();
    db.documents['compartments/SD-0124_comp_6']!['dosage'] = 'changed';
    db.changes.add(null);
    await tester.pump();
    await tester.tap(find.text('Confirm & Save'));
    await tester.pumpAndSettle();
    expect(db.writes, isEmpty);
    expect(find.textContaining('inventory changed'), findsOneWidget);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets('schedule warns when inventory cannot be checked', (tester) async {
    final docs = emptyDevice();
    docs['schedules/daily'] = {
      'patientUid': 'patient-a', 'deviceId': 'SD-0124',
      'medicationName': 'Carvedilol', 'dosage': '1 tablet',
      'compCode': 'C6', 'frequency': 'Daily', 'isActive': true,
      'scheduledTime': Timestamp.fromDate(DateTime.now()),
    };
    final db = _MemoryFirestore(docs)
      ..streamErrors['compartments'] = FirebaseException(
          plugin: 'cloud_firestore', code: 'permission-denied');
    await tester.pumpWidget(_medicationScreen(db, section: 'schedule'));
    await settleData(tester);
    expect(find.textContaining('Cannot verify schedules against Pill Inventory'), findsOneWidget);
    expect(db.writes, isEmpty);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets('schedule warns that Sleep Mode pauses automatic dosing', (tester) async {
    final docs = emptyDevice();
    docs['devices/SD-0124'] = standbyDevice(active: true, requested: true);
    final db = _MemoryFirestore(docs);
    await tester.pumpWidget(_medicationScreen(db, section: 'schedule'));
    await settleData(tester);
    expect(find.text('Dispenser is in standby'), findsOneWidget);
    expect(find.textContaining('Scheduled dispensing is paused'), findsOneWidget);
    expect(find.text('Review and resume'), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets('patient also sees the Sleep Mode schedule warning', (tester) async {
    final docs = emptyDevice();
    docs['devices/SD-0124'] = standbyDevice(active: true, requested: true);
    final db = _MemoryFirestore(docs);
    await tester.pumpWidget(_medicationScreen(db,
        patientUid: null, isCaregiver: false, section: 'schedule'));
    await settleData(tester);
    expect(find.text('Dispenser is in standby'), findsOneWidget);
    expect(find.textContaining('Scheduled dispensing is paused'), findsOneWidget);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets('unknown or stale standby state cannot hide a safety hold or offer resume', (tester) async {
    for (final device in [
      standbyDevice(known: false, safetyHold: true),
      standbyDevice(safetyHold: true, standbySeen: DateTime.now().subtract(const Duration(minutes: 3))),
    ]) {
      final docs = emptyDevice();
      docs['devices/SD-0124'] = device;
      final db = _MemoryFirestore(docs);
      await tester.pumpWidget(_medicationScreen(db, section: 'schedule'));
      await settleData(tester);
      expect(find.text('Dispenser status unavailable'), findsOneWidget);
      expect(find.text('Automatic dispensing is paused'), findsOneWidget);
      expect(find.text('Review and resume'), findsNothing);
      await tester.pumpWidget(const SizedBox.shrink());
      db.dispose();
    }
  });

  testWidgets('missing standby report shows unknown even without a safety hold', (tester) async {
    final docs = emptyDevice();
    docs['devices/SD-0124'] = standbyDevice()..remove('standbyEspLastSeen');
    final db = _MemoryFirestore(docs);
    await tester.pumpWidget(_medicationScreen(db, section: 'schedule'));
    await settleData(tester);
    expect(find.text('Dispenser status unavailable'), findsOneWidget);
    expect(find.text('Review and resume'), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets('sleep and a safety hold remain separate and cannot be resumed asleep', (tester) async {
    final docs = emptyDevice();
    docs['devices/SD-0124'] = standbyDevice(active: true, requested: true, safetyHold: true);
    final db = _MemoryFirestore(docs);
    await tester.pumpWidget(_medicationScreen(db, section: 'schedule'));
    await settleData(tester);
    expect(find.text('Dispenser is in standby'), findsOneWidget);
    expect(find.text('Automatic dispensing is paused'), findsOneWidget);
    expect(find.text('Review and resume'), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets('awake standby-capable device keeps separate safety-hold review', (tester) async {
    final docs = emptyDevice();
    docs['devices/SD-0124'] = standbyDevice(safetyHold: true);
    final db = _MemoryFirestore(docs);
    await tester.pumpWidget(_medicationScreen(db, section: 'schedule'));
    await settleData(tester);
    expect(find.text('Automatic dispensing is paused'), findsOneWidget);
    expect(find.text('Review and resume'), findsOneWidget);
    expect(find.text('Dispenser is in standby'), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets('legacy firmware ignores leftover standby fields', (tester) async {
    final docs = emptyDevice();
    docs['devices/SD-0124'] = standbyDevice(active: true, safetyHold: true, version: 'v3.4.35');
    final db = _MemoryFirestore(docs);
    await tester.pumpWidget(_medicationScreen(db, section: 'schedule'));
    await settleData(tester);
    expect(find.text('Automatic dispensing is paused'), findsOneWidget);
    expect(find.text('Review and resume'), findsOneWidget);
    expect(find.text('Dispenser is in standby'), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets('pending sleep warns that schedules may still run until confirmed', (tester) async {
    final docs = emptyDevice();
    docs['devices/SD-0124'] = standbyDevice(requested: true, requestId: 'sleep-2', espId: 'wake-1');
    final db = _MemoryFirestore(docs);
    await tester.pumpWidget(_medicationScreen(db, section: 'schedule'));
    await settleData(tester);
    expect(find.text('Dispenser status changing'), findsOneWidget);
    expect(find.textContaining('may still run until the dispenser confirms'), findsOneWidget);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets('resume requires explicit inspection confirmation before sending',
      (tester) async {
    final device = <String, dynamic>{
      'patientUid': 'patient-a',
      'isOnline': true,
      'lastHeartbeat': Timestamp.fromDate(DateTime.now()),
      'autoDispensePaused': true,
      'firmwareVersion': 'v3.4.29',
    };
    final docs = emptyDevice();
    docs['devices/SD-0124'] = device;
    var writes = 0;
    final service = HardwareService(
      getIdToken: (_) async => 'token',
      readDevice: (_) async => device,
      newId: () => 'resume-1',
      client: MockClient((request) async {
        if (request.method == 'PUT') {
          writes++;
          expect(jsonDecode(request.body)['type'], 'resume_schedules');
          return http.Response('{}', 200);
        }
        if (request.url.path.endsWith('resume-1.json')) {
          return http.Response('{"id":"resume-1","status":"completed"}', 200);
        }
        return http.Response('null', 200);
      }),
    );
    final db = _MemoryFirestore(docs);
    await tester.pumpWidget(
        _medicationScreen(db, section: 'schedule', hardwareService: service));
    await settleData(tester);
    await tester.tap(find.text('Review and resume'));
    await tester.pumpAndSettle();
    expect(find.textContaining('may dispense immediately'), findsOneWidget);
    expect(
        tester
            .widget<FilledButton>(
                find.widgetWithText(FilledButton, 'Confirm resume'))
            .onPressed,
        isNull);
    expect(writes, 0);
    await tester.tap(find.byType(CheckboxListTile));
    await tester.pump();
    await tester.tap(find.text('Confirm resume'));
    await tester.pumpAndSettle();
    expect(writes, 1);
    expect(find.textContaining('Resume acknowledged'), findsOneWidget);
    expect(find.text('Automatic dispensing resumed'), findsOneWidget);
    expect(find.text('Automatic dispensing is paused'), findsNothing);

    await db.collection('devices').doc('SD-0124').update(<String, dynamic>{
      'autoDispensePaused': false,
      'lastHeartbeat': Timestamp.fromDate(DateTime.now()),
    });
    await tester.pumpAndSettle();
    expect(find.text('Automatic dispensing resumed'), findsNothing);
    expect(find.text('Automatic dispensing is paused'), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });
  testWidgets(
      'intermediate heartbeat during resume command does not keep the paused banner stuck',
      (tester) async {
    final initialHeartbeat = DateTime.now().subtract(const Duration(seconds: 20));
    final device = <String, dynamic>{
      'deviceId': 'SD-0124',
      'patientUid': 'patient-a',
      'isOnline': true,
      'lastHeartbeat': Timestamp.fromDate(initialHeartbeat),
      'autoDispensePaused': true,
      'firmwareVersion': 'v3.4.29',
    };
    final docs = emptyDevice();
    docs['devices/SD-0124'] = device;
    final db = _MemoryFirestore(docs);
    final service = HardwareService(
      getIdToken: (_) async => 'token',
      readDevice: (_) async => device,
      newId: () => 'resume-race-1',
      client: MockClient((request) async {
        if (request.method == 'PUT') {
          await db.collection('devices').doc('SD-0124').update(<String, dynamic>{
            'lastHeartbeat': Timestamp.fromDate(DateTime.now()),
            'autoDispensePaused': true,
          });
          return http.Response('{}', 200);
        }
        if (request.url.path.endsWith('resume-race-1.json')) {
          return http.Response(
              '{"id":"resume-race-1","status":"completed"}', 200);
        }
        return http.Response('null', 200);
      }),
    );
    await tester.pumpWidget(
        _medicationScreen(db, section: 'schedule', hardwareService: service));
    await settleData(tester);
    await tester.tap(find.text('Review and resume'));
    await tester.pumpAndSettle();
    await tester.tap(find.byType(CheckboxListTile));
    await tester.pump();
    await tester.tap(find.text('Confirm resume'));
    await tester.pumpAndSettle();
    expect(find.text('Automatic dispensing resumed'), findsOneWidget);
    expect(find.text('Automatic dispensing is paused'), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });
  testWidgets(
      'schedule warns when the latest device reports automatic dosing paused',
      (tester) async {
    final docs = emptyDevice();
    docs['devices/SD-0124'] = {
      'patientUid': 'patient-a',
      'isOnline': true,
      'lastHeartbeat': Timestamp.fromDate(DateTime.now()),
      'autoDispensePaused': true,
    };
    final db = _MemoryFirestore(docs);
    await tester.pumpWidget(_medicationScreen(db, section: 'schedule'));
    await settleData(tester);
    expect(find.text('Automatic dispensing is paused'), findsOneWidget);
    expect(find.textContaining('inspect the last dose'), findsOneWidget);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets(
      'stale device status does not imply automatic schedules are ready',
      (tester) async {
    final docs = emptyDevice();
    docs['devices/SD-0124'] = {
      'patientUid': 'patient-a',
      'isOnline': true,
      'lastHeartbeat': Timestamp.fromDate(
          DateTime.now().subtract(const Duration(minutes: 5))),
      'autoDispensePaused': false,
    };
    final db = _MemoryFirestore(docs);
    await tester.pumpWidget(_medicationScreen(db, section: 'schedule'));
    await settleData(tester);
    expect(find.textContaining('current scheduling status is unknown'),
        findsOneWidget);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets(
      'current empty slots exclude old device medications and explain setup',
      (tester) async {
    final docs = emptyDevice();
    for (var slot = 1; slot <= 10; slot++) {
      docs['compartments/comp_$slot'] = {
        'deviceId': 'SMARTDOSE_OLD',
        'patientUid': 'patient-a',
        'compartmentNumber': slot,
        'medicationName': 'Old device medication $slot',
        'dosage': 'Old dose',
        'stockCount': 20,
      };
    }
    final db = _MemoryFirestore(docs);
    await tester.pumpWidget(_medicationScreen(db));
    await settleData(tester);
    expect(find.text('Empty / Unassigned'), findsNWidgets(10));
    expect(find.text('Assign Medication'), findsNWidgets(10));
    expect(find.textContaining('Old device medication'), findsNothing);
    expect(find.textContaining('Assign a medication to a compartment below'),
        findsOneWidget);
    expect(
        db.queries.where((q) => q.path == 'compartments').every((q) =>
            q.filters['patientUid'] == 'patient-a' &&
            q.filters['deviceId'] == 'SD-0124'),
        isTrue);

    await tester.tap(find.text('Schedule'));
    await settleData(tester);
    await tester.tap(find.text('Schedule medication'));
    await tester.pumpAndSettle();
    expect(find.text('Inventory Setup Needed'), findsOneWidget);
    expect(find.textContaining('Old device medication'), findsNothing);
    expect(db.writes, isEmpty);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets('canonical slot wins over same-device legacy duplicate',
      (tester) async {
    final docs = emptyDevice();
    docs['compartments/comp_1'] = {
      ...docs['compartments/SD-0124_comp_1']!,
      'medicationName': 'Duplicate legacy medication',
      'stockCount': 12,
    };
    // Return all documents to also exercise defensive client scope filtering.
    docs['compartments/foreign_1'] = {
      ...docs['compartments/comp_1']!,
      'patientUid': 'another-patient',
      'medicationName': 'Other patient medication',
    };
    final db = _MemoryFirestore(docs)..ignoreQueryFilters = true;
    await tester.pumpWidget(_medicationScreen(db));
    await settleData(tester);
    expect(find.text('Empty / Unassigned'), findsNWidgets(10));
    expect(find.text('Duplicate legacy medication'), findsNothing);
    expect(find.text('Other patient medication'), findsNothing);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets('inventory permission error displays retry and can recover',
      (tester) async {
    final db = _MemoryFirestore(emptyDevice())
      ..streamErrors['compartments'] = FirebaseException(
          plugin: 'cloud_firestore', code: 'permission-denied');
    await tester.pumpWidget(_medicationScreen(db));
    await settleData(tester);
    expect(find.text('Could not load pill inventory'), findsOneWidget);
    expect(find.textContaining('patient has approved your connection'),
        findsOneWidget);
    expect(find.byType(SmartDoseLoading), findsNothing);
    expect(find.text('Assign Medication'), findsNothing);
    db.streamErrors.clear();
    await tester.tap(find.text('Retry'));
    await settleData(tester);
    expect(find.text('Empty / Unassigned'), findsNWidgets(10));
    expect(find.text('Could not load pill inventory'), findsNothing);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets('silent inventory stops loading after initial deadline',
      (tester) async {
    final db = _MemoryFirestore(emptyDevice())
      ..silentCollections.add('compartments');
    await tester.pumpWidget(_medicationScreen(db));
    await settleData(tester);
    expect(find.byType(SmartDoseLoading), findsOneWidget);
    await tester.pump(const Duration(seconds: 1));
    await tester.pump();
    expect(find.text('Could not load pill inventory'), findsOneWidget);
    expect(find.text('Retry'), findsOneWidget);
    expect(find.byType(SmartDoseLoading), findsNothing);
    expect(find.text('Assign Medication'), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets(
      'opening inventory uses the snapshot already received on Schedule',
      (tester) async {
    final db = _MemoryFirestore(emptyDevice())
      ..broadcastCollections.add('compartments');
    await tester.pumpWidget(_medicationScreen(db, section: 'schedule'));
    await settleData(tester);
    await tester.tap(find.text('Pill Inventory'));
    await settleData(tester);
    expect(find.text('Empty / Unassigned'), findsNWidgets(10));
    expect(db.listenCounts['compartments'], 1);
    await tester.pump(const Duration(seconds: 2));
    expect(find.text('Empty / Unassigned'), findsNWidgets(10));
    expect(find.text('Could not load pill inventory'), findsNothing);
    expect(find.byType(SmartDoseLoading), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets('schedule errors are visible and never become an empty schedule',
      (tester) async {
    final db = _MemoryFirestore(emptyDevice())
      ..streamErrors['schedules'] = FirebaseException(
          plugin: 'cloud_firestore', code: 'permission-denied');
    await tester.pumpWidget(_medicationScreen(db, section: 'schedule'));
    await settleData(tester);
    expect(find.text('Could not load medication schedules'), findsOneWidget);
    expect(find.text('No medications scheduled'), findsNothing);
    expect(find.byType(SmartDoseLoading), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets('unpaired caregiver never queries caregiver-owned patient data',
      (tester) async {
    final db = _MemoryFirestore(emptyDevice());
    await tester.pumpWidget(_medicationScreen(db, patientUid: null));
    await settleData(tester);
    expect(find.textContaining('Connect to a patient first'), findsOneWidget);
    expect(find.text('Assign Medication'), findsNothing);
    expect(db.queries, isEmpty);
    expect(db.profileReads, isEmpty);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets(
      'caregiver can assign medication, schedule it and refill its physical slot',
      (tester) async {
    final db = _MemoryFirestore(emptyDevice());
    await tester.pumpWidget(_medicationScreen(db));
    await settleData(tester);
    await tester.ensureVisible(find.text('Assign Medication').first);
    await tester.tap(find.text('Assign Medication').first);
    await tester.pumpAndSettle();
    final fields = find.byType(TextField);
    await tester.enterText(fields.at(0), 'Entered medication');
    await tester.enterText(fields.at(1), 'Entered dose');
    await tester.enterText(fields.at(2), '7');
    await tester.enterText(fields.at(3), '15');
    await tester.ensureVisible(find.text('Save Compartment Details'));
    await tester.tap(find.text('Save Compartment Details'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Save Changes'));
    await tester.pumpAndSettle();
    expect(db.writes, ['compartments/SD-0124_comp_1']);
    final saved = db.documents[db.writes.single]!;
    expect(saved['medicationName'], 'Entered medication');
    expect(saved['dosage'], 'Entered dose');
    expect(saved['stockCount'], 7);
    expect(saved['maxCapacity'], 15);
    expect(saved['deviceId'], 'SD-0124');
    expect(saved['patientUid'], 'patient-a');

    await tester.ensureVisible(find.text('Schedule'));
    await tester.tap(find.text('Schedule'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Schedule medication'));
    await tester.pumpAndSettle();
    expect(find.text('Inventory Setup Needed'), findsNothing);
    await tester.ensureVisible(find.text('Save Schedule'));
    await tester.tap(find.text('Save Schedule'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Confirm & Save'));
    await tester.pumpAndSettle();
    final schedule =
        db.documents.entries.singleWhere((e) => e.key.startsWith('schedules/'));
    expect(schedule.value['deviceId'], 'SD-0124');
    expect(schedule.value['patientUid'], 'patient-a');
    expect(schedule.value['compCode'], 'C1');
    expect(schedule.value['medicationName'], 'Entered medication');
    expect(schedule.value['dosage'], 'Entered dose');
    expect(schedule.value['isActive'], isTrue);
    expect(schedule.value['scheduledTime'], isA<Timestamp>());
    expect(find.text('Entered medication'), findsOneWidget);

    await tester.tap(find.text('Pill Inventory'));
    await tester.pumpAndSettle();
    await tester.ensureVisible(find.text('Refill'));
    await tester.tap(find.text('Refill'));
    await tester.pumpAndSettle();
    await tester.tap(find.widgetWithText(ElevatedButton, 'Confirm Refill'));
    await tester.pumpAndSettle();
    expect(db.documents['compartments/SD-0124_comp_1']!['stockCount'], 15);
    expect(db.documents['compartments/SD-0124_comp_1']!['medicationName'],
        'Entered medication');
    expect(
        db.documents['compartments/SD-0124_comp_1']!['dosage'], 'Entered dose');
    expect(db.writes, [
      'compartments/SD-0124_comp_1',
      schedule.key,
      'compartments/SD-0124_comp_1'
    ]);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets('stalled patient lookup times out and retry reconnects',
      (tester) async {
    final db = _MemoryFirestore(emptyDevice());
    final pendingProfile = Completer<DocumentSnapshot<Map<String, dynamic>>>();
    db.pendingProfile = pendingProfile.future;
    await tester.pumpWidget(_medicationScreen(db));
    await settleData(tester);
    await tester.pump(const Duration(seconds: 1));
    await tester.pump();
    expect(find.text('Could not load pill inventory'), findsOneWidget);
    db.pendingProfile = null;
    await tester.tap(find.text('Retry'));
    await settleData(tester);
    expect(find.text('Empty / Unassigned'), findsNWidgets(10));
    pendingProfile.complete(_MemoryDocumentSnapshot(db, 'users/patient-a'));
    await tester.pump();
    expect(find.text('Empty / Unassigned'), findsNWidgets(10));
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets('a failed patient lookup stays readable across section changes',
      (tester) async {
    final db = _MemoryFirestore(emptyDevice());
    final profile = Completer<DocumentSnapshot<Map<String, dynamic>>>();
    db.pendingProfile = profile.future;
    await tester.pumpWidget(_medicationScreen(db, section: 'schedule'));
    profile.completeError(FirebaseException(
        plugin: 'cloud_firestore', code: 'permission-denied'));
    await settleData(tester);
    expect(find.text('Could not load medication schedules'), findsOneWidget);
    await tester.tap(find.text('Pill Inventory'));
    await settleData(tester);
    expect(find.text('Could not load pill inventory'), findsOneWidget);
    await tester.tap(find.text('Schedule'));
    await settleData(tester);
    expect(find.text('Could not load medication schedules'), findsOneWidget);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets(
      'a connection closed before data is an error, not empty inventory',
      (tester) async {
    final db = _MemoryFirestore(emptyDevice())
      ..closedCollections.add('compartments');
    await tester.pumpWidget(_medicationScreen(db));
    await settleData(tester);
    expect(find.text('Could not load pill inventory'), findsOneWidget);
    expect(find.text('Assign Medication'), findsNothing);
    expect(find.byType(SmartDoseLoading), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets('blank dosage and invalid stock cannot invent inventory values',
      (tester) async {
    final db = _MemoryFirestore(emptyDevice());
    await tester.pumpWidget(_medicationScreen(db));
    await settleData(tester);
    await tester.ensureVisible(find.text('Assign Medication').first);
    await tester.tap(find.text('Assign Medication').first);
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(TextField).at(0), 'Entered medication');
    await tester.enterText(find.byType(TextField).at(2), 'not a count');
    await tester.ensureVisible(find.text('Save Compartment Details'));
    await tester.tap(find.text('Save Compartment Details'));
    await tester.pump();
    expect(find.textContaining('Enter dosage details'), findsOneWidget);
    expect(find.text('Confirm Assignment'), findsNothing);
    expect(db.writes, isEmpty);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets(
      'schedule cards reflect Taken, Dispensed, Missed, and Upcoming from dispensing logs and overdue window',
      (tester) async {
    final fixedNow = DateTime(2026, 10, 25, 14, 0);
    final docs = emptyDevice();
    docs['schedules/sched-taken'] = {
      'patientUid': 'patient-a',
      'deviceId': 'SD-0124',
      'medicationName': 'Med Taken',
      'dosage': '10 mg',
      'compCode': 'C1',
      'frequency': 'Daily',
      'isActive': true,
      'scheduledTime': Timestamp.fromDate(DateTime(2026, 10, 1, 8, 0)),
    };
    docs['schedules/sched-dispensed'] = {
      'patientUid': 'patient-a',
      'deviceId': 'SD-0124',
      'medicationName': 'Med Dispensed',
      'dosage': '20 mg',
      'compCode': 'C2',
      'frequency': 'Daily',
      'isActive': true,
      'scheduledTime': Timestamp.fromDate(DateTime(2026, 10, 1, 10, 0)),
    };
    docs['schedules/sched-missed'] = {
      'patientUid': 'patient-a',
      'deviceId': 'SD-0124',
      'medicationName': 'Med Missed',
      'dosage': '30 mg',
      'compCode': 'C7',
      'frequency': 'Daily',
      'isActive': true,
      'scheduledTime': Timestamp.fromDate(DateTime(2026, 10, 1, 13, 0)),
    };
    docs['schedules/sched-upcoming'] = {
      'patientUid': 'patient-a',
      'deviceId': 'SD-0124',
      'medicationName': 'Med Upcoming',
      'dosage': '40 mg',
      'compCode': 'C8',
      'frequency': 'Daily',
      'isActive': true,
      'scheduledTime': Timestamp.fromDate(DateTime(2026, 10, 1, 18, 0)),
    };
    docs['dispensingLogs/log-taken'] = {
      'patientUid': 'patient-a',
      'deviceId': 'SD-0124',
      'medicationName': 'Med Taken',
      'status': 'taken',
      'patientConfirmedBy': 'patient-a',
      'eventTimeKnown': true,
      'timestamp': Timestamp.fromDate(DateTime(2026, 10, 25, 8, 2)),
    };
    docs['dispensingLogs/log-dispensed'] = {
      'patientUid': 'patient-a',
      'deviceId': 'SD-0124',
      'medicationName': 'Med Dispensed',
      'status': 'dispensed',
      'irVerified': true,
      'eventTimeKnown': true,
      'timestamp': Timestamp.fromDate(DateTime(2026, 10, 25, 10, 1)),
    };
    final db = _MemoryFirestore(docs);
    await tester.pumpWidget(
        _medicationScreen(db, section: 'schedule', now: () => fixedNow));
    await settleData(tester);
    expect(find.text('Taken'), findsOneWidget);
    expect(find.text('Dispensed'), findsOneWidget);
    expect(find.text('Missed'), findsOneWidget);
    expect(find.text('Upcoming'), findsOneWidget);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });
}

// These fakes exercise rendered stream, query and form behavior. Authorization
// is verified separately against the Firebase emulator.
class _MemoryFirestore implements FirebaseFirestore {
  final Map<String, Map<String, dynamic>> documents;
  final List<_MemoryQuery> queries = [];
  final List<String> profileReads = [];
  final List<String> writes = [];
  final Map<String, Object> streamErrors = {};
  final Set<String> silentCollections = {};
  final Set<String> closedCollections = {};
  final Set<String> broadcastCollections = {};
  final Map<String, int> listenCounts = {};
  final List<StreamController<QuerySnapshot<Map<String, dynamic>>>> broadcasts =
      [];
  final List<StreamSubscription<void>> forwardingSubscriptions = [];
  Future<DocumentSnapshot<Map<String, dynamic>>>? pendingProfile;
  final changes = StreamController<void>.broadcast();
  bool ignoreQueryFilters = false;
  _MemoryFirestore(this.documents);

  void dispose() {
    for (final subscription in forwardingSubscriptions) {
      unawaited(subscription.cancel());
    }
    for (final controller in broadcasts) {
      unawaited(controller.close());
    }
    unawaited(changes.close());
  }

  @override
  dynamic noSuchMethod(Invocation invocation) {
    if (invocation.memberName == #collection) {
      return _MemoryCollection(
          this, invocation.positionalArguments.first as String);
    }
    return super.noSuchMethod(invocation);
  }
}

class _MemoryQuery implements Query<Map<String, dynamic>> {
  final _MemoryFirestore database;
  final String path;
  final Map<String, dynamic> filters;
  _MemoryQuery(this.database, this.path, [this.filters = const {}]);

  QuerySnapshot<Map<String, dynamic>> snapshot() => _MemoryQuerySnapshot([
        for (final entry in database.documents.entries)
          if (entry.key.startsWith('$path/') &&
              !entry.key.substring(path.length + 1).contains('/') &&
              (database.ignoreQueryFilters ||
                  filters.entries.every(
                      (filter) => entry.value[filter.key] == filter.value)))
            _MemoryQueryDocument(database, entry.key),
      ]);

  @override
  dynamic noSuchMethod(Invocation invocation) {
    if (invocation.memberName == #where) {
      return _MemoryQuery(database, path, {
        ...filters,
        invocation.positionalArguments.first as String:
            invocation.namedArguments[#isEqualTo],
      });
    }
    if (invocation.memberName == #snapshots) {
      database.queries.add(this);
      if (database.broadcastCollections.contains(path)) {
        final controller =
            StreamController<QuerySnapshot<Map<String, dynamic>>>.broadcast(
          onListen: () => database.listenCounts
              .update(path, (value) => value + 1, ifAbsent: () => 1),
        );
        database.broadcasts.add(controller);
        scheduleMicrotask(() => controller.add(snapshot()));
        database.forwardingSubscriptions.add(
            database.changes.stream.listen((_) => controller.add(snapshot())));
        return controller.stream;
      }
      return Stream<QuerySnapshot<Map<String, dynamic>>>.multi((sink) {
        database.listenCounts
            .update(path, (value) => value + 1, ifAbsent: () => 1);
        if (database.closedCollections.contains(path)) {
          sink.close();
          return;
        }
        final error = database.streamErrors[path];
        if (error != null) {
          sink.addError(error);
        } else if (!database.silentCollections.contains(path)) {
          sink.add(snapshot());
        }
        final subscription =
            database.changes.stream.listen((_) => sink.add(snapshot()));
        sink.onCancel = subscription.cancel;
      });
    }
    if (invocation.memberName == #get) {
      database.queries.add(this);
      return Future<QuerySnapshot<Map<String, dynamic>>>.value(snapshot());
    }
    return super.noSuchMethod(invocation);
  }
}

class _MemoryCollection extends _MemoryQuery
    implements CollectionReference<Map<String, dynamic>> {
  _MemoryCollection(super.database, super.path);

  @override
  dynamic noSuchMethod(Invocation invocation) {
    if (invocation.memberName == #doc) {
      final id = invocation.positionalArguments.isEmpty ||
              invocation.positionalArguments.first == null
          ? 'generated-${database.writes.length}'
          : invocation.positionalArguments.first;
      return _MemoryDocument(database, '$path/$id');
    }
    if (invocation.memberName == #add) {
      final reference = _MemoryDocument(
          database, '$path/generated-${database.writes.length}');
      return reference
          .set(invocation.positionalArguments.first as Map<String, dynamic>)
          .then<DocumentReference<Map<String, dynamic>>>((_) => reference);
    }
    return super.noSuchMethod(invocation);
  }
}

class _MemoryDocument implements DocumentReference<Map<String, dynamic>> {
  final _MemoryFirestore database;
  final String documentPath;
  _MemoryDocument(this.database, this.documentPath);

  @override
  dynamic noSuchMethod(Invocation invocation) {
    if (invocation.memberName == #path) return documentPath;
    if (invocation.memberName == #snapshots) {
      return Stream<DocumentSnapshot<Map<String, dynamic>>>.multi((sink) {
        sink.add(_MemoryDocumentSnapshot(database, documentPath));
        final sub = database.changes.stream.listen(
            (_) => sink.add(_MemoryDocumentSnapshot(database, documentPath)));
        sink.onCancel = sub.cancel;
      });
    }
    if (invocation.memberName == #get) {
      database.profileReads.add(documentPath);
      if (database.pendingProfile != null) return database.pendingProfile;
      return Future<DocumentSnapshot<Map<String, dynamic>>>.value(
          _MemoryDocumentSnapshot(database, documentPath));
    }
    if (invocation.memberName == #set || invocation.memberName == #update) {
      database.writes.add(documentPath);
      database.documents[documentPath] = {
        ...?database.documents[documentPath],
        for (final entry
            in (invocation.positionalArguments.first as Map<String, dynamic>)
                .entries)
          entry.key: entry.value == FieldValue.serverTimestamp()
              ? Timestamp.now()
              : entry.value,
      };
      database.changes.add(null);
      return Future<void>.value();
    }
    return super.noSuchMethod(invocation);
  }
}

class _MemoryDocumentSnapshot
    implements DocumentSnapshot<Map<String, dynamic>> {
  final _MemoryFirestore database;
  final String path;
  _MemoryDocumentSnapshot(this.database, this.path);

  @override
  dynamic noSuchMethod(Invocation invocation) {
    if (invocation.memberName == #id) return path.split('/').last;
    if (invocation.memberName == #data) return database.documents[path];
    if (invocation.memberName == #reference) {
      return _MemoryDocument(database, path);
    }
    return super.noSuchMethod(invocation);
  }
}

class _MemoryQueryDocument extends _MemoryDocumentSnapshot
    implements QueryDocumentSnapshot<Map<String, dynamic>> {
  _MemoryQueryDocument(super.database, super.path);
}

class _MemoryQuerySnapshot implements QuerySnapshot<Map<String, dynamic>> {
  final List<QueryDocumentSnapshot<Map<String, dynamic>>> documents;
  _MemoryQuerySnapshot(this.documents);

  @override
  dynamic noSuchMethod(Invocation invocation) {
    if (invocation.memberName == #docs) return documents;
    return super.noSuchMethod(invocation);
  }
}
