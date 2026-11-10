import 'dart:async';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:smartdose/shared/widgets/mjpeg_stream_view.dart';

class ControlledCameraClient extends http.BaseClient {
  final response = Completer<http.StreamedResponse>();
  final List<http.BaseRequest> requests = [];
  bool closed = false;
  @override
  Future<http.StreamedResponse> send(http.BaseRequest request) {
    requests.add(request);
    return response.future;
  }

  @override
  void close() {
    closed = true;
  }
}

Widget camera(http.Client Function() factory, String url,
        {bool online = true, double height = 180}) =>
    MaterialApp(
        home: Scaffold(
            body: Center(
                child: SizedBox(
      width: 320,
      height: height,
      child: MjpegStreamView(
          streamUrl: url,
          isOnline: online,
          clientFactory: factory,
          connectTimeout: const Duration(seconds: 5),
          frameTimeout: const Duration(seconds: 1),
          retryDelay: const Duration(seconds: 3)),
    ))));

Future<void> settle(WidgetTester tester) async {
  for (var i = 0; i < 4; i++) {
    await tester.pump();
  }
}

void main() {
  testWidgets(
      'disposing a pending connection prevents late subscriptions and retry',
      (tester) async {
    final client = ControlledCameraClient();
    var created = 0;
    http.Client factory() {
      created++;
      return client;
    }

    await tester.pumpWidget(camera(factory, 'https://camera.invalid/stream'));
    await tester.pumpWidget(const SizedBox.shrink());
    client.response.complete(http.StreamedResponse(const Stream.empty(), 200));
    await settle(tester);
    await tester.pump(const Duration(seconds: 6));
    expect(client.closed, isTrue);
    expect(created, 1);
    expect(tester.takeException(), isNull);
  });

  for (final oldError in [false, true]) {
    testWidgets(
        'late old camera ${oldError ? 'failure' : 'headers'} cannot close new connection',
        (tester) async {
      final first = ControlledCameraClient();
      final second = ControlledCameraClient();
      final clients = [first, second];
      var created = 0;
      http.Client factory() => clients[created++];
      await tester
          .pumpWidget(camera(factory, 'https://camera-a.invalid/stream'));
      expect(first.requests.single.url.host, 'camera-a.invalid');
      await tester
          .pumpWidget(camera(factory, 'https://camera-b.invalid/stream'));
      expect(first.closed, isTrue);
      expect(second.requests.single.url.host, 'camera-b.invalid');
      if (oldError) {
        first.response.completeError(StateError('Old request failed late'));
      } else {
        first.response
            .complete(http.StreamedResponse(const Stream.empty(), 503));
      }
      await settle(tester);
      expect(second.closed, isFalse);
      expect(created, 2);
      expect(find.text('Stream interrupted'), findsNothing);
      second.response
          .complete(http.StreamedResponse(const Stream.empty(), 200));
      await tester.pumpWidget(const SizedBox.shrink());
      await settle(tester);
      expect(second.closed, isTrue);
      await tester.pump(const Duration(seconds: 5));
      expect(created, 2);
      expect(tester.takeException(), isNull);
    });
  }

  testWidgets(
      'silent body times out and manual reconnect cancels scheduled retry',
      (tester) async {
    final first = ControlledCameraClient();
    final second = ControlledCameraClient();
    final clients = [first, second];
    var created = 0;
    http.Client factory() => clients[created++];
    final firstBody = StreamController<List<int>>();
    final secondBody = StreamController<List<int>>();
    await tester.pumpWidget(camera(factory, 'https://camera.invalid/stream'));
    first.response.complete(http.StreamedResponse(firstBody.stream, 200));
    await settle(tester);
    await tester.pump(const Duration(seconds: 1));
    await tester.pump();
    expect(first.closed, isTrue);
    expect(find.text('Stream interrupted'), findsOneWidget);
    await tester.tap(find.text('Retry Now'));
    await settle(tester);
    second.response.complete(http.StreamedResponse(secondBody.stream, 200));
    await settle(tester);
    // Invalid/non-frame bytes must not postpone the first-frame deadline.
    secondBody.add([1, 2, 3]);
    await tester.pump();
    await tester.pumpWidget(
        camera(factory, 'https://camera.invalid/stream', online: false));
    await tester.pump(const Duration(seconds: 5));
    expect(created, 2);
    expect(second.closed, isTrue);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());
    unawaited(firstBody.close());
    unawaited(secondBody.close());
  });

  testWidgets('offline and error camera states fit compact video panels',
      (tester) async {
    final client = ControlledCameraClient();
    http.Client factory() => client;
    await tester.pumpWidget(camera(factory, '', online: false, height: 85));
    await settle(tester);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(
        camera(factory, 'https://camera.invalid/stream', height: 85));
    client.response.complete(http.StreamedResponse(const Stream.empty(), 503));
    await settle(tester);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());
  });
}
