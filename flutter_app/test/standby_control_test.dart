import 'dart:async';

import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:smartdose/features/dashboard/widgets/standby_control.dart';
import 'package:smartdose/services/patient_scope.dart';

void main() {
  final now = DateTime.utc(2026, 11, 8, 4);
  Map<String, dynamic> data({
    bool desired = false,
    bool esp = false,
    bool pi = false,
    String desiredId = 'initial',
    String espId = 'initial',
    String piId = 'initial',
    DateTime? espSeen,
    DateTime? piSeen,
  }) =>
      {
        'patientUid': 'patient-a',
        'firmwareVersion': 'v3.4.38',
        'isOnline': true,
        'lastHeartbeat': Timestamp.fromDate(espSeen ?? now),
        'standbyEspLastSeen': Timestamp.fromDate(espSeen ?? now),
        'standbyEspCapable': true,
        'standbyEspStateKnown': true,
        'standbyCameraCapable': true,
        'standbyRequested': desired,
        'standbyRequestId': desiredId,
        'standbyEspActive': esp,
        'standbyEspRequestId': espId,
        'standbyCameraActive': pi,
        'standbyCameraRequestId': piId,
        'standbyCameraLastSeen': Timestamp.fromDate(piSeen ?? now),
      };

  test('both matching fresh acknowledgements are required', () {
    expect(StandbyView.fromDevice(data(), now).confirmed, false);
    expect(
        StandbyView.fromDevice(
                data(
                    desired: true,
                    esp: true,
                    pi: true,
                    desiredId: 'new',
                    espId: 'new',
                    piId: 'new'),
                now)
            .confirmed,
        true);
    expect(
        StandbyView.fromDevice(
                data(
                    desired: true,
                    esp: true,
                    pi: true,
                    desiredId: 'new',
                    espId: 'new',
                    piId: 'old'),
                now)
            .confirmed,
        isNull);
    expect(
        StandbyView.fromDevice(
                data(piSeen: now.subtract(const Duration(minutes: 3))), now)
            .confirmed,
        isNull);
  });

  test('fresh generic heartbeat cannot revive an old standby acknowledgement', () {
    final oldReport = data(desired: true, esp: true, pi: true)
      ..['standbyEspLastSeen'] =
          Timestamp.fromDate(now.subtract(const Duration(minutes: 3)));
    final stale = StandbyView.fromDevice(oldReport, now);
    expect(stale.ready, false);
    expect(stale.confirmed, isNull);
    expect(stale.canWake, true);
    final missingReport = data()..remove('standbyEspLastSeen');
    final missing = StandbyView.fromDevice(missingReport, now);
    expect(missing.ready, false);
    expect(missing.confirmed, isNull);
    expect(missing.canWake, true);
  });

  test('new devices and unknown ESP state are never reported ready', () {
    final old = <String, dynamic>{
      'isOnline': true,
      'lastHeartbeat': Timestamp.fromDate(now)
    };
    expect(StandbyView.fromDevice(old, now).confirmed, isNull);
    expect(StandbyView.fromDevice(old, now).ready, false);
    final downgraded = data()
      ..['firmwareVersion'] = 'v3.4.35'
      ..['standbyCameraCapable'] = false;
    expect(StandbyView.fromDevice(downgraded, now).canWake, false,
        reason:
            'capability fields may remain in Firebase after firmware downgrade');
    expect(StandbyView.fromDevice(downgraded, now).confirmed, isNull);
    expect(StandbyView.fromDevice(downgraded, now).ready, false);
    downgraded['standbyCameraCapable'] = true;
    expect(StandbyView.fromDevice(downgraded, now).canWake, true,
        reason: 'an explicit wake can still reach the Pi');
    expect(StandbyView.fromDevice(downgraded, now).confirmed, isNull);
    downgraded['standbyCameraCapable'] = false;
    downgraded['standbyRequested'] = true;
    expect(StandbyView.fromDevice(downgraded, now).canWake, true,
        reason:
            'an existing standby request must have an explicit recovery path');
    expect(StandbyView.supportsFirmware('v3.4.38'), true);
    expect(StandbyView.supportsFirmware('v3.5.0'), true);
    expect(StandbyView.supportsFirmware('v3.4.37'), false);
    expect(StandbyView.supportsFirmware('v3.4.38-beta'), false);
    final unknown = data()..['standbyEspStateKnown'] = false;
    expect(StandbyView.fromDevice(unknown, now).confirmed, isNull);
    expect(StandbyView.fromDevice(unknown, now).canWake, true);
    final first = data()
      ..remove('standbyRequested')
      ..remove('standbyRequestId')
      ..remove('standbyCameraActive')
      ..remove('standbyCameraRequestId')
      ..['cameraOnline'] = true
      ..['cameraLastSeen'] = Timestamp.fromDate(now);
    expect(StandbyView.fromDevice(first, now).confirmed, false);
    first['cameraLastSeen'] =
        Timestamp.fromDate(now.subtract(const Duration(minutes: 3)));
    expect(StandbyView.fromDevice(first, now).confirmed, isNull);
  });

  testWidgets('unpaired or stale devices cannot send standby requests',
      (tester) async {
    var sent = 0;
    Future<void> request(
        String id, String patient, bool desired, String requestId) async {
      sent++;
    }

    await tester.pumpWidget(MaterialApp(
        home: Scaffold(
            body: StandbyControl(
      patientUid: null,
      requestStandby: request,
    ))));
    expect(find.byType(Switch), findsNothing);
    final stream = StreamController<Map<String, dynamic>?>();
    await tester.pumpWidget(MaterialApp(
        home: Scaffold(
            body: StandbyControl(
      patientUid: 'patient-a',
      readDeviceId: (_) async => 'SD-0124',
      watchDevice: (_) => stream.stream,
      requestStandby: request,
      now: () => now,
    ))));
    await tester.pump();
    stream.add(data(espSeen: now.subtract(const Duration(minutes: 3))));
    await tester.pump();
    expect(find.byType(Switch), findsNothing);
    expect(sent, 0);
    await tester.pumpWidget(const SizedBox());
    unawaited(stream.close());
  });

  testWidgets('request is not shown as completed before both devices confirm',
      (tester) async {
    final stream = StreamController<Map<String, dynamic>?>();
    final calls = <String>[];
    await tester.pumpWidget(MaterialApp(
        home: Scaffold(
            body: StandbyControl(
      patientUid: 'patient-a',
      readDeviceId: (_) async => 'SD-0124',
      watchDevice: (_) => stream.stream,
      now: () => now,
      newRequestId: () => 'new',
      requestStandby: (id, patient, desired, requestId) async {
        calls.add('$id:$patient:$desired:$requestId');
      },
    ))));
    await tester.pump();
    stream.add(data());
    await tester.pump();
    await tester.pump();
    expect(tester.widget<Switch>(find.byType(Switch)).onChanged, isNotNull,
        reason:
            'a fresh paired initial state must allow the requested transition');
    await tester.tap(find.byType(Switch));
    await tester.pumpAndSettle();
    expect(find.textContaining('Scheduled dispensing stops'), findsOneWidget);
    await tester.tap(find.text('Turn on standby'));
    await tester.pumpAndSettle();
    expect(calls, ['SD-0124:patient-a:true:new']);
    expect(find.textContaining('Waiting for'), findsOneWidget);
    stream.add(data(desired: true, esp: true, desiredId: 'new', espId: 'new'));
    await tester.pump();
    await tester.pump();
    expect(
        find.textContaining('ESP32 confirmed; waiting for Pi'), findsOneWidget);
    stream.add(data(
        desired: true,
        esp: true,
        pi: true,
        desiredId: 'new',
        espId: 'new',
        piId: 'new'));
    await tester.pump();
    await tester.pump();
    expect(find.textContaining('Standby on'), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
    unawaited(stream.close());
  });

  testWidgets('unknown ESP requires explicit wake initialization',
      (tester) async {
    final stream = StreamController<Map<String, dynamic>?>();
    final calls = <bool>[];
    await tester.pumpWidget(MaterialApp(
        home: Scaffold(
            body: StandbyControl(
      patientUid: 'patient-a',
      readDeviceId: (_) async => 'SD-0124',
      watchDevice: (_) => stream.stream,
      now: () => now,
      requestStandby: (_, __, desired, ___) async {
        calls.add(desired);
      },
    ))));
    await tester.pump();
    stream.add(data()..['standbyEspStateKnown'] = false);
    await tester.pump();
    await tester.pump();
    expect(find.textContaining('status unknown'), findsOneWidget);
    expect(find.byType(Switch), findsNothing);
    expect(calls, isEmpty);
    await tester.tap(find.text('Wake / initialize'));
    await tester.pumpAndSettle();
    expect(find.textContaining('does not clear a separate safety pause'),
        findsOneWidget);
    expect(find.textContaining('not replayed'), findsOneWidget);
    expect(find.textContaining('may be unavailable until the next minute'),
        findsOneWidget);
    expect(find.textContaining('physical SOS button remains available'),
        findsOneWidget);
    expect(find.textContaining('ESP32 and camera may return separately'),
        findsOneWidget);
    expect(find.textContaining('The dispenser may resume before the camera reconnects'),
        findsOneWidget);
    expect(find.textContaining('The app waits for both devices to confirm'),
        findsOneWidget);
    await tester.tap(find.text('Initialize'));
    await tester.pumpAndSettle();
    expect(calls, [false]);
    expect(find.textContaining('Wake requested'), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
    unawaited(stream.close());
  });

  testWidgets('a partial sleep can only be deliberately reversed to wake',
      (tester) async {
    final stream = StreamController<Map<String, dynamic>?>();
    final calls = <bool>[];
    await tester.pumpWidget(MaterialApp(
        home: Scaffold(
            body: StandbyControl(
      patientUid: 'patient-a',
      readDeviceId: (_) async => 'SD-0124',
      watchDevice: (_) => stream.stream,
      now: () => now,
      requestStandby: (_, __, desired, ___) async {
        calls.add(desired);
      },
    ))));
    await tester.pump();
    stream
        .add(data(desired: true, desiredId: 'next', esp: true, espId: 'next'));
    await tester.pump();
    await tester.pump();
    expect(
        find.textContaining('ESP32 confirmed; waiting for Pi'), findsOneWidget);
    expect(find.byType(Switch), findsNothing);
    expect(calls, isEmpty);
    await tester.tap(find.text('Wake / initialize'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Initialize'));
    await tester.pumpAndSettle();
    expect(calls, [false]);
    expect(find.textContaining('Wake requested'), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
    unawaited(stream.close());
  });

  testWidgets('a Pi-only acknowledgement is shown as partial', (tester) async {
    final stream = StreamController<Map<String, dynamic>?>();
    await tester.pumpWidget(MaterialApp(
        home: Scaffold(
            body: StandbyControl(
      patientUid: 'patient-a',
      readDeviceId: (_) async => 'SD-0124',
      watchDevice: (_) => stream.stream,
      now: () => now,
      requestStandby: (_, __, ___, ____) async {},
    ))));
    await tester.pump();
    stream.add(data(desired: true, desiredId: 'new', pi: true, piId: 'new'));
    await tester.pump();
    await tester.pump();
    expect(
        find.textContaining('Pi confirmed; waiting for ESP32'), findsOneWidget);
    expect(find.byType(Switch), findsNothing);
    await tester.pumpWidget(const SizedBox());
    unawaited(stream.close());
  });

  testWidgets('stale Pi allows only an explicitly confirmed wake request',
      (tester) async {
    final stream = StreamController<Map<String, dynamic>?>();
    final calls = <bool>[];
    await tester.pumpWidget(MaterialApp(
        home: Scaffold(
            body: StandbyControl(
      patientUid: 'patient-a',
      readDeviceId: (_) async => 'SD-0124',
      watchDevice: (_) => stream.stream,
      now: () => now,
      requestStandby: (_, __, desired, ___) async {
        calls.add(desired);
      },
    ))));
    await tester.pump();
    stream.add(data(piSeen: now.subtract(const Duration(minutes: 3))));
    await tester.pump();
    await tester.pump();
    expect(find.byType(Switch), findsNothing);
    expect(calls, isEmpty);
    await tester.tap(find.text('Wake / initialize'));
    await tester.pumpAndSettle();
    expect(find.textContaining('only take effect after it reconnects'),
        findsOneWidget);
    await tester.tap(find.text('Initialize'));
    await tester.pumpAndSettle();
    expect(calls, [false]);
    expect(find.textContaining('Wake requested'), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
    unawaited(stream.close());
  });

  testWidgets('ESP can be initialized even when Pi capability is absent',
      (tester) async {
    final stream = StreamController<Map<String, dynamic>?>();
    final calls = <bool>[];
    await tester.pumpWidget(MaterialApp(
        home: Scaffold(
            body: StandbyControl(
      patientUid: 'patient-a',
      readDeviceId: (_) async => 'SD-0124',
      watchDevice: (_) => stream.stream,
      now: () => now,
      requestStandby: (_, __, desired, ___) async {
        calls.add(desired);
      },
    ))));
    await tester.pump();
    stream.add(data()
      ..['standbyEspStateKnown'] = false
      ..remove('standbyCameraCapable')
      ..remove('standbyCameraLastSeen'));
    await tester.pump();
    await tester.pump();
    expect(find.byType(Switch), findsNothing);
    await tester.tap(find.text('Wake / initialize'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Initialize'));
    await tester.pumpAndSettle();
    expect(calls, [false]);
    expect(find.textContaining('Wake requested'), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
    unawaited(stream.close());
  });

  testWidgets('Pi can receive explicit wake while ESP is unavailable or older',
      (tester) async {
    final stream = StreamController<Map<String, dynamic>?>();
    final calls = <bool>[];
    await tester.pumpWidget(MaterialApp(
        home: Scaffold(
            body: StandbyControl(
      patientUid: 'patient-a',
      readDeviceId: (_) async => 'SD-0124',
      watchDevice: (_) => stream.stream,
      now: () => now,
      requestStandby: (_, __, desired, ___) async {
        calls.add(desired);
      },
    ))));
    await tester.pump();
    stream.add(data()
      ..['firmwareVersion'] = 'v3.4.35'
      ..['standbyEspCapable'] = false
      ..['standbyEspStateKnown'] = false);
    await tester.pump();
    await tester.pump();
    expect(find.byType(Switch), findsNothing);
    await tester.tap(find.text('Wake / initialize'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Initialize'));
    await tester.pumpAndSettle();
    expect(calls, [false]);
    expect(find.textContaining('Wake requested'), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
    unawaited(stream.close());
  });

  testWidgets('a changed device owner cannot receive a request',
      (tester) async {
    final stream = StreamController<Map<String, dynamic>?>();
    var sent = 0;
    await tester.pumpWidget(MaterialApp(
        home: Scaffold(
            body: StandbyControl(
      patientUid: 'patient-a',
      readDeviceId: (_) async => 'SD-0124',
      watchDevice: (_) => stream.stream,
      now: () => now,
      requestStandby: (_, __, ___, ____) async {
        sent++;
      },
    ))));
    await tester.pump();
    stream.add(data()..['patientUid'] = 'someone-else');
    await tester.pump();
    await tester.pump();
    expect(find.textContaining('Device link changed'), findsOneWidget);
    expect(find.byType(Switch), findsNothing);
    expect(sent, 0);
    await tester.pumpWidget(const SizedBox());
    unawaited(stream.close());
  });

  testWidgets('standby safety dialog fits a small phone with large text',
      (tester) async {
    tester.view.physicalSize = const Size(320, 480);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    final stream = StreamController<Map<String, dynamic>?>();
    await tester.pumpWidget(MaterialApp(
      builder: (context, child) => MediaQuery(
        data: MediaQuery.of(context)
            .copyWith(textScaler: const TextScaler.linear(1.6)),
        child: child!,
      ),
      home: Scaffold(
          body: StandbyControl(
        patientUid: 'patient-a',
        readDeviceId: (_) async => 'SD-0124',
        watchDevice: (_) => stream.stream,
        now: () => now,
        requestStandby: (_, __, ___, ____) async {},
      )),
    ));
    await tester.pump();
    stream.add(data());
    await tester.pump();
    await tester.pump();
    await tester.tap(find.byType(Switch));
    await tester.pumpAndSettle();
    expect(find.text('Turn on standby'), findsOneWidget);
    expect(tester.takeException(), isNull);
    await tester.tap(find.text('Cancel'));
    await tester.pumpAndSettle();
    stream.add(data()..['standbyEspStateKnown'] = false);
    await tester.pump();
    await tester.pump();
    await tester.tap(find.text('Wake / initialize'));
    await tester.pumpAndSettle();
    expect(find.text('Initialize'), findsOneWidget);
    expect(tester.takeException(), isNull);
    await tester.tap(find.text('Cancel'));
    await tester.pumpAndSettle();
    await tester.pumpWidget(const SizedBox());
    unawaited(stream.close());
  });

  testWidgets('changing patient while confirmation is open cancels the action',
      (tester) async {
    final stream = StreamController<Map<String, dynamic>?>.broadcast();
    final selected = ValueNotifier('patient-a');
    var calls = 0;
    await tester.pumpWidget(MaterialApp(
        home: Scaffold(
            body: ValueListenableBuilder<String>(
                valueListenable: selected,
                builder: (_, patient, __) => StandbyControl(
                      patientUid: patient,
                      readDeviceId: (_) async => 'SD-0124',
                      watchDevice: (_) => stream.stream,
                      now: () => now,
                      requestStandby: (_, __, ___, ____) async {
                        calls++;
                      },
                    )))));
    await tester.pump();
    await tester.pump();
    stream.add(data());
    await tester.pump();
    await tester.pump();
    await tester.tap(find.byType(Switch));
    await tester.pumpAndSettle();
    selected.value = 'patient-b';
    await tester.pump();
    await tester.tap(find.text('Turn on standby'));
    await tester.pumpAndSettle();
    expect(calls, 0);
    await tester.pumpWidget(const SizedBox());
    unawaited(stream.close());
    selected.dispose();
  });

  testWidgets('a denied request is not shown as sent or confirmed',
      (tester) async {
    final stream = StreamController<Map<String, dynamic>?>();
    var calls = 0;
    await tester.pumpWidget(MaterialApp(
        home: Scaffold(
            body: StandbyControl(
      patientUid: 'patient-a',
      readDeviceId: (_) async => 'SD-0124',
      watchDevice: (_) => stream.stream,
      now: () => now,
      requestStandby: (_, __, ___, ____) async {
        calls++;
        throw FirebaseException(
            plugin: 'cloud_firestore', code: 'permission-denied');
      },
    ))));
    await tester.pump();
    stream.add(data());
    await tester.pump();
    await tester.pump();
    await tester.tap(find.byType(Switch));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Turn on standby'));
    await tester.pumpAndSettle();
    expect(calls, 1);
    expect(find.textContaining('Request denied'), findsOneWidget);
    expect(tester.widget<Switch>(find.byType(Switch)).value, false);
    expect(tester.widget<Switch>(find.byType(Switch)).onChanged, isNotNull);
    await tester.pumpWidget(const SizedBox());
    unawaited(stream.close());
  });

  testWidgets('an uncertain write is not retried or shown as complete',
      (tester) async {
    final stream = StreamController<Map<String, dynamic>?>();
    var calls = 0;
    var clock = now;
    await tester.pumpWidget(MaterialApp(
        home: Scaffold(
            body: StandbyControl(
      patientUid: 'patient-a',
      readDeviceId: (_) async => 'SD-0124',
      watchDevice: (_) => stream.stream,
      now: () => clock,
      requestStandby: (_, __, ___, ____) async {
        calls++;
        throw TimeoutException('outcome unknown');
      },
    ))));
    await tester.pump();
    stream.add(data());
    await tester.pump();
    await tester.pump();
    await tester.tap(find.byType(Switch));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Turn on standby'));
    await tester.pumpAndSettle();
    expect(calls, 1);
    expect(find.textContaining('Waiting for'), findsOneWidget);
    expect(find.byType(Switch), findsNothing);
    clock = now.add(const Duration(seconds: 121));
    await tester.pump(const Duration(seconds: 5));
    expect(find.textContaining('Status not confirmed'), findsOneWidget);
    expect(find.text('Wake / initialize'), findsOneWidget);
    expect(calls, 1);
    await tester.pumpWidget(const SizedBox());
    unawaited(stream.close());
  });

  for (final caregiver in [false, true]) {
    testWidgets(
        '${caregiver ? 'caregiver' : 'patient'} targets the approved patient device',
        (tester) async {
      final selectedUid = patientUidForAccount(
          isCaregiver: caregiver,
          currentUid: caregiver ? 'caregiver-a' : 'patient-a',
          linkedPatientUid: caregiver ? 'patient-a' : null);
      final stream = StreamController<Map<String, dynamic>?>();
      final targets = <String>[];
      await tester.pumpWidget(MaterialApp(
          home: Scaffold(
              body: StandbyControl(
        patientUid: selectedUid,
        readDeviceId: (patient) async {
          targets.add('lookup:$patient');
          return 'SD-0124';
        },
        watchDevice: (_) => stream.stream,
        now: () => now,
        requestStandby: (id, patient, desired, _) async {
          targets.add('request:$id:$patient:$desired');
        },
      ))));
      await tester.pump();
      stream.add(data());
      await tester.pump();
      await tester.pump();
      await tester.tap(find.byType(Switch));
      await tester.pumpAndSettle();
      expect(find.textContaining('Scheduled dispensing stops'), findsOneWidget);
      expect(find.textContaining('app emergency dispensing are unavailable'),
          findsOneWidget);
      expect(find.textContaining('physical SOS button remains available'),
          findsOneWidget);
      await tester.tap(find.text('Turn on standby'));
      await tester.pumpAndSettle();
      expect(targets, ['lookup:patient-a', 'request:SD-0124:patient-a:true']);
      await tester.pumpWidget(const SizedBox());
      unawaited(stream.close());
    });
  }
}
