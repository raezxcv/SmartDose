import 'dart:async';
import 'dart:io';
import 'dart:typed_data';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:smartdose/shared/widgets/dispense_evidence_image.dart';
import 'package:smartdose/shared/widgets/dispenser_code_dialog.dart';

Future<void> flush(WidgetTester tester) async {
  for (var i = 0; i < 5; i++) {
    await tester.pump();
  }
}

void main() {
  testWidgets('private photo scope changes ignore a late previous image',
      (tester) async {
    final old = Completer<Uint8List?>();
    final jpeg = File('test/fixtures/camera_frame.jpg').readAsBytesSync();
    Future<Uint8List?> load(String path) =>
        path.contains('patient-a') ? old.future : Future.value(jpeg);
    Widget photo(String patient) => MaterialApp(
        home: SizedBox(
            height: 240,
            child: DispenseEvidenceImage(
                path: 'dispense_captures/$patient/SD-0124/event.jpg',
                load: load)));
    await tester.pumpWidget(photo('patient-a'));
    await flush(tester);
    await tester.pumpWidget(photo('patient-b'));
    await flush(tester);
    old.complete(Uint8List.fromList([...jpeg, 1]));
    await flush(tester);
    final image = tester.widget<Image>(find.byType(Image));
    expect((image.image as MemoryImage).bytes, jpeg);
    await tester.pumpWidget(const SizedBox.shrink());
  });
  testWidgets('denied private photo offers retry instead of a false capture',
      (tester) async {
    var attempts = 0;
    Future<Uint8List?> load(String _) async {
      attempts++;
      throw StateError('Denied');
    }

    await tester.pumpWidget(MaterialApp(
        home: SizedBox(
            height: 240,
            child: DispenseEvidenceImage(
                path: 'dispense_captures/patient/SD-0124/event.jpg',
                load: load))));
    await flush(tester);
    expect(find.textContaining('Photo unavailable.'), findsOneWidget);
    await tester.tap(find.text('Retry photo'));
    await flush(tester);
    expect(attempts, 2);
    await tester.pumpWidget(const SizedBox.shrink());
  });
  testWidgets(
      'physical LCD PIN form rejects incomplete input and returns a typed claim',
      (tester) async {
    DispenserPairingInput? result;
    await tester.pumpWidget(MaterialApp(
        home: Builder(
            builder: (context) => TextButton(
                onPressed: () async {
                  result =
                      await requestDispenserCode(context, deviceId: 'SD-0124');
                },
                child: const Text('Link hardware')))));
    await tester.tap(find.text('Link hardware'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Connect'));
    await tester.pump();
    expect(find.text('Enter all six digits.'), findsOneWidget);
    await tester.enterText(find.byType(TextFormField).last, '012345');
    await tester.tap(find.text('Connect'));
    await tester.pumpAndSettle();
    expect(result!.deviceId, 'SD-0124');
    expect(result!.pin, '012345');
    await tester.pumpWidget(const SizedBox.shrink());
  });
}
