import 'dart:async';

import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:smartdose/features/dashboard/screens/device_connected_screen.dart';

Widget deviceScreen({
  String? patientUid = 'patient-a',
  DeviceIdReader? readDeviceId,
  DeviceStatusWatcher? watchDevice,
  String? Function()? currentUserUid,
}) =>
    MaterialApp(
        home: DeviceConnectedScreen(
      patientUid: patientUid,
      readDeviceId: readDeviceId,
      watchDevice: watchDevice,
      currentUserUid: currentUserUid,
      loadTimeout: const Duration(seconds: 1),
    ));

Map<String, dynamic> deviceData({bool fresh = true}) => {
      'model': 'Test dispenser',
      'isOnline': true,
      'lastHeartbeat': Timestamp.fromDate(DateTime.now()
          .subtract(fresh ? Duration.zero : const Duration(minutes: 5))),
    };

void main() {
  testWidgets('online device has controls without manual servo adjustment',
      (tester) async {
    final updates = StreamController<Map<String, dynamic>?>();
    await tester.pumpWidget(deviceScreen(
      readDeviceId: (_) async => 'SD-0124',
      watchDevice: (_) => updates.stream,
    ));
    await tester.pump();
    updates.add(deviceData());
    await tester.pump();
    expect(find.text('ESP32 Servo Motor Control'), findsNothing);
    expect(find.text('Device Controls'), findsOneWidget);
    expect(find.text('Force Sync Data'), findsOneWidget);
    await tester.pumpWidget(const SizedBox.shrink());
    unawaited(updates.close());
  });

  testWidgets('a stalled profile lookup stops loading and offers retry',
      (tester) async {
    final profile = Completer<String?>();
    await tester.pumpWidget(deviceScreen(readDeviceId: (_) => profile.future));
    await tester.pump();
    expect(find.byType(CircularProgressIndicator), findsOneWidget);
    await tester.pump(const Duration(seconds: 1));
    expect(find.text('Device status is taking too long'), findsOneWidget);
    expect(find.text('Retry'), findsOneWidget);
    expect(find.byType(CircularProgressIndicator), findsNothing);
    profile.complete('SD-OLD');
    await tester.pump();
    expect(find.text('Device status is taking too long'), findsOneWidget);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('denied device stream replaces spinner with caregiver guidance',
      (tester) async {
    final updates = StreamController<Map<String, dynamic>?>();
    await tester.pumpWidget(deviceScreen(
      readDeviceId: (_) async => 'SD-0124',
      watchDevice: (_) => updates.stream,
    ));
    await tester.pump();
    updates.addError(FirebaseException(
        plugin: 'cloud_firestore', code: 'permission-denied'));
    await tester.pump();
    expect(find.text('Device access unavailable'), findsOneWidget);
    expect(
        find.textContaining('patient has accepted your caregiver connection'),
        findsOneWidget);
    expect(find.byType(CircularProgressIndicator), findsNothing);
    expect(find.text('ESP32 Servo Motor Control'), findsNothing);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());
    unawaited(updates.close());
  });

  testWidgets('retry reconnects and a readable fresh heartbeat displays online',
      (tester) async {
    final first = StreamController<Map<String, dynamic>?>();
    final second = StreamController<Map<String, dynamic>?>();
    var attempts = 0;
    await tester.pumpWidget(deviceScreen(
      readDeviceId: (_) async => 'SD-0124',
      watchDevice: (_) => ++attempts == 1 ? first.stream : second.stream,
    ));
    await tester.pump();
    first.addError(FirebaseException(
        plugin: 'cloud_firestore', code: 'permission-denied'));
    await tester.pump();
    await tester.tap(find.text('Retry'));
    await tester.pump();
    second.add(deviceData());
    await tester.pump();
    expect(attempts, 2);
    expect(find.text('Online'), findsOneWidget);
    expect(find.text('Device access unavailable'), findsNothing);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());
    unawaited(first.close());
    unawaited(second.close());
  });

  testWidgets('a silent device stream times out instead of spinning forever',
      (tester) async {
    final updates = StreamController<Map<String, dynamic>?>();
    await tester.pumpWidget(deviceScreen(
      readDeviceId: (_) async => 'SD-0124',
      watchDevice: (_) => updates.stream,
    ));
    await tester.pump();
    await tester.pump(const Duration(seconds: 1));
    expect(find.text('Device status is taking too long'), findsOneWidget);
    expect(find.byType(CircularProgressIndicator), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
    unawaited(updates.close());
  });

  testWidgets(
      'a missing or deleted device record clears stale hardware controls',
      (tester) async {
    final updates = StreamController<Map<String, dynamic>?>();
    await tester.pumpWidget(deviceScreen(
      readDeviceId: (_) async => 'SD-0124',
      watchDevice: (_) => updates.stream,
    ));
    await tester.pump();
    updates.add(deviceData());
    await tester.pump();
    expect(find.text('Online'), findsOneWidget);
    updates.add(null);
    await tester.pump();
    expect(find.text('Dispenser record not found'), findsOneWidget);
    expect(find.text('Online'), findsNothing);
    expect(find.text('ESP32 Servo Motor Control'), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
    unawaited(updates.close());
  });

  testWidgets('an old heartbeat displays offline after the record loads',
      (tester) async {
    final updates = StreamController<Map<String, dynamic>?>();
    await tester.pumpWidget(deviceScreen(
      readDeviceId: (_) async => 'SD-0124',
      watchDevice: (_) => updates.stream,
    ));
    await tester.pump();
    updates.add(deviceData(fresh: false));
    await tester.pump();
    expect(find.text('Offline'), findsOneWidget);
    expect(find.byType(CircularProgressIndicator), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
    unawaited(updates.close());
  });

  testWidgets('signed out and unpaired accounts do not remain loading',
      (tester) async {
    await tester
        .pumpWidget(deviceScreen(patientUid: null, currentUserUid: () => null));
    await tester.pump();
    expect(find.text('Sign in required'), findsOneWidget);
    expect(find.byType(CircularProgressIndicator), findsNothing);
    await tester.pumpWidget(const SizedBox.shrink());
    await tester.pumpWidget(deviceScreen(readDeviceId: (_) async => null));
    await tester.pump();
    expect(find.text('No Dispenser Connected'), findsOneWidget);
    expect(find.text('Enter Device Serial ID'), findsOneWidget);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('changing patient ignores the previous pending lookup',
      (tester) async {
    final first = Completer<String?>();
    final updates = StreamController<Map<String, dynamic>?>();
    var watchedIds = <String>[];
    Future<String?> read(String uid) async {
      if (uid == 'patient-a') return first.future;
      return 'SD-NEW';
    }
    Stream<Map<String, dynamic>?> watch(String id) {
      watchedIds.add(id);
      return updates.stream;
    }

    await tester
        .pumpWidget(deviceScreen(readDeviceId: read, watchDevice: watch));
    await tester.pump();
    await tester.pumpWidget(deviceScreen(
        patientUid: 'patient-b', readDeviceId: read, watchDevice: watch));
    await tester.pump();
    first.complete('SD-OLD');
    await tester.pump();
    updates.add(deviceData(fresh: false));
    await tester.pump();
    expect(watchedIds, ['SD-NEW']);
    expect(find.text('Offline'), findsOneWidget);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());
    unawaited(updates.close());
  });
}
