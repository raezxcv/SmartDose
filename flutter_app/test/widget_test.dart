import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';

import 'package:smartdose/main.dart';

void main() {
  testWidgets('App paints startup before Firebase is ready', (tester) async {
    final initialization = Completer<void>();
    startSmartDose(initialize: () => initialization.future);
    await tester.pump();
    await tester.pump();
    expect(find.byType(MaterialApp), findsOneWidget);
    expect(find.text('SmartDose'), findsOneWidget);
    expect(find.text('Starting…'), findsOneWidget);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());
  });
}
