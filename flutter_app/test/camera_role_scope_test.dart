import 'dart:async';
import 'dart:convert';
import 'dart:io';
import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:smartdose/features/dashboard/screens/camera_feed_screen.dart';
import 'package:smartdose/shared/widgets/mjpeg_stream_view.dart';
import 'support/memory_firestore.dart';

final currentTime = DateTime(2026, 10, 25, 12);
Map<String, Map<String, dynamic>> cameraRecords() => {
      'users/patient-a': {'deviceId': 'DEVICE-A'},
      'users/patient-b': {'deviceId': 'DEVICE-B'},
      'devices/DEVICE-A': {
        'cameraOnline': true,
        'cameraPatientUid': 'patient-a',
        'cameraDeviceId': 'DEVICE-A',
        'cameraStreamUrl': 'https://camera.invalid/stream?token=test',
        'cameraLastSeen': Timestamp.fromDate(currentTime)
      },
      'devices/DEVICE-B': {'isOnline': true},
    };

class WaitingCameraClient extends http.BaseClient {
  final requests = <http.BaseRequest>[];
  final frames = StreamController<List<int>>();
  bool closed = false;
  @override
  Future<http.StreamedResponse> send(http.BaseRequest request) {
    requests.add(request);
    return Future.value(http.StreamedResponse(frames.stream, 200, headers: {
      'content-type': 'multipart/x-mixed-replace; boundary=frame'
    }));
  }

  @override
  void close() {
    closed = true;
    unawaited(frames.close());
  }
}

Widget camera(MemoryFirestore db,
        {String? patient = 'patient-a',
        String user = 'caregiver-a',
        http.Client Function()? clientFactory,
        DateTime Function()? clock}) =>
    MaterialApp(
        home: CameraFeedScreen(
            patientUid: patient,
            firestore: db,
            currentUserUid: () => user,
            cameraClientFactory: clientFactory ?? WaitingCameraClient.new,
            loadTimeout: const Duration(seconds: 1),
            clock: clock ?? () => currentTime));

Future<void> settle(WidgetTester tester) async {
  for (var i = 0; i < 8; i++) {
    await tester.pump();
  }
}

void main() {
  testWidgets(
      'Pi multipart JPEG frames render LIVE across network chunk boundaries',
      (tester) async {
    final db = MemoryFirestore(cameraRecords());
    final client = WaitingCameraClient();
    final jpeg = File('test/fixtures/camera_frame.jpg').readAsBytesSync();
    await tester.pumpWidget(camera(db, clientFactory: () => client));
    await settle(tester);
    final header = utf8.encode(
        '--frame\r\nContent-Type: image/jpeg\r\nContent-Length: ${jpeg.length}\r\n\r\n');
    client.frames.add([...header, jpeg.first]);
    await settle(tester);
    expect(find.text('LIVE'), findsNothing);
    client.frames.add([...jpeg.skip(1), 13, 10]);
    await settle(tester);
    await tester.runAsync(() async {
      await Future<void>.delayed(const Duration(milliseconds: 20));
    });
    await tester.pump();
    expect(find.text('LIVE'), findsOneWidget);
    expect(find.byType(Image), findsOneWidget);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  for (final role in ['patient', 'caregiver']) {
    testWidgets('$role resolves its patient camera without an explicit target',
        (tester) async {
      final data = cameraRecords();
      data['users/patient-a']!['role'] = 'patient';
      data['users/caregiver-a'] = {'role': 'caregiver'};
      data['pairings/approved'] = {
        'caregiverUid': 'caregiver-a',
        'patientUid': 'patient-a',
        'status': 'active'
      };
      final db = MemoryFirestore(data);
      await tester.pumpWidget(camera(db,
          patient: null,
          user: role == 'patient' ? 'patient-a' : 'caregiver-a'));
      await settle(tester);
      expect(
          tester.widget<MjpegStreamView>(find.byType(MjpegStreamView)).isOnline,
          isTrue);
      expect(
          db.queries
              .where((q) => q.path == 'dispensingLogs')
              .single
              .filters['patientUid'],
          'patient-a');
      await tester.pumpWidget(const SizedBox.shrink());
      db.dispose();
    });
  }

  testWidgets('unpaired caregiver never falls back to its own device',
      (tester) async {
    final data = cameraRecords();
    data['users/caregiver-a'] = {'role': 'caregiver', 'deviceId': 'DEVICE-A'};
    final db = MemoryFirestore(data);
    await tester.pumpWidget(camera(db, patient: null));
    await settle(tester);
    expect(
        tester.widget<MjpegStreamView>(find.byType(MjpegStreamView)).isOnline,
        isFalse);
    expect(db.queries.where((q) => q.path == 'dispensingLogs'), isEmpty);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets('new tunnel URL reconnects and closes the previous stream',
      (tester) async {
    final db = MemoryFirestore(cameraRecords());
    final clients = <WaitingCameraClient>[];
    http.Client factory() {
      final client = WaitingCameraClient();
      clients.add(client);
      return client;
    }

    await tester.pumpWidget(camera(db, clientFactory: factory));
    await settle(tester);
    expect(clients.single.requests.single.url.host, 'camera.invalid');
    db.documents['devices/DEVICE-A']!['cameraStreamUrl'] =
        'https://new.invalid/stream?token=new';
    db.changes.add(null);
    await settle(tester);
    expect(clients.first.closed, isTrue);
    expect(clients.last.requests.single.url.toString(),
        'https://new.invalid/stream?token=new');
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  for (final success in [true, false]) {
    testWidgets(
        'photo fetch ${success ? 'shows a real snapshot' : 'reports camera failure'} without a fake cloud trigger',
        (tester) async {
      final db = MemoryFirestore(cameraRecords());
      final jpeg = File('test/fixtures/camera_frame.jpg').readAsBytesSync();
      Uri? requested;
      var created = 0;
      http.Client factory() => created++ == 0
          ? WaitingCameraClient()
          : MockClient((request) async {
              requested = request.url;
              return http.Response.bytes(
                  success ? jpeg : [], success ? 200 : 503,
                  headers: {'content-type': 'image/jpeg'});
            });
      await tester.pumpWidget(camera(db, clientFactory: factory));
      await settle(tester);
      await tester.tap(find.text('Take Photo'));
      await settle(tester);
      await tester.pump(const Duration(milliseconds: 300));
      expect(
          requested.toString(), 'https://camera.invalid/snapshot?token=test');
      expect(db.writes, isEmpty);
      if (success) {
        expect(find.text('Camera snapshot'), findsOneWidget);
        await tester.tap(find.text('Close'));
        await tester.pump(const Duration(milliseconds: 300));
      } else {
        expect(
            find.textContaining('Could not capture a photo.'), findsOneWidget);
      }
      await tester.pumpWidget(const SizedBox.shrink());
      db.dispose();
    });
  }

  testWidgets(
      'camera does not call incomplete or unknown outcomes taken or verified',
      (tester) async {
    for (final outcome in <String?, String>{
      'partial': 'Partial dispense',
      'failed': 'Dispense failed',
      'rejected': 'Dispense rejected',
      'unknown': 'Outcome unknown',
      null: 'Outcome unknown',
    }.entries) {
      final data = cameraRecords();
      data['dispensingLogs/outcome'] = {
        'patientUid': 'patient-a',
        'deviceId': 'DEVICE-A',
        'medicationName': 'Current medication',
        'status': outcome.key,
        'dosage': 'Entered dose',
        'verified': false,
        'timestamp': Timestamp.fromDate(currentTime),
      };
      final db = MemoryFirestore(data);
      await tester.pumpWidget(camera(db));
      await settle(tester);
      expect(find.text(outcome.value), findsOneWidget);
      expect(find.text('Medicine Taken'), findsNothing);
      expect(find.textContaining('Verified by dispenser'), findsNothing);
      expect(tester.takeException(), isNull);
      await tester.pumpWidget(const SizedBox.shrink());
      db.dispose();
    }
  });

  testWidgets(
      'caregiver camera follows linked patient and ignores late old lookup',
      (tester) async {
    final db = MemoryFirestore(cameraRecords());
    final pending = Completer<DocumentSnapshot<Map<String, dynamic>>>();
    db.pendingProfile = pending.future;
    await tester.pumpWidget(camera(db));
    await settle(tester);
    db.pendingProfile = null;
    await tester.pumpWidget(camera(db, patient: 'patient-b'));
    await settle(tester);
    expect(
        tester.widget<MjpegStreamView>(find.byType(MjpegStreamView)).isOnline,
        isFalse);
    pending.complete(MemoryDocumentSnapshot(db, 'users/patient-a'));
    await settle(tester);
    expect(
        tester.widget<MjpegStreamView>(find.byType(MjpegStreamView)).isOnline,
        isFalse);
    expect(db.profileReads, ['users/patient-a', 'users/patient-b']);
    expect(
        db.queries
            .where((q) => q.path == 'dispensingLogs')
            .every((q) => q.filters['patientUid'] != 'caregiver-a'),
        isTrue);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets(
      'camera initial activity errors show retry and controls do not resubscribe',
      (tester) async {
    final db = MemoryFirestore(cameraRecords())
      ..streamErrors['dispensingLogs'] = FirebaseException(
          plugin: 'cloud_firestore', code: 'permission-denied');
    await tester.pumpWidget(camera(db));
    await settle(tester);
    expect(find.text('Could not load camera activity.'), findsOneWidget);
    final queries = db.queries.length;
    await tester.pump(const Duration(seconds: 4));
    await tester.pump();
    expect(db.queries.length, queries);
    db.streamErrors.clear();
    await tester.tap(find.text('Retry activity'));
    await settle(tester);
    expect(find.text('Could not load camera activity.'), findsNothing);
    expect(find.text('No activity yet'), findsOneWidget);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });

  testWidgets('camera freshness expires without another Firestore update',
      (tester) async {
    final db = MemoryFirestore(cameraRecords());
    var time = currentTime;
    await tester.pumpWidget(camera(db, clock: () => time));
    await settle(tester);
    expect(
        tester.widget<MjpegStreamView>(find.byType(MjpegStreamView)).isOnline,
        isTrue);
    time = currentTime.add(const Duration(minutes: 6));
    await tester.pump(const Duration(seconds: 30));
    await tester.pump();
    expect(
        tester.widget<MjpegStreamView>(find.byType(MjpegStreamView)).isOnline,
        isFalse);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());
    db.dispose();
  });
}
