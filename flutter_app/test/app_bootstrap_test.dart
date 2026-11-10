import 'dart:async';

import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:smartdose/core/startup/app_bootstrap.dart';

Widget readyApp(BuildContext _) =>
    const MaterialApp(home: Scaffold(body: Text('App is ready')));

void main() {
  testWidgets('shows local startup while platform initialization is pending',
      (tester) async {
    final initialization = Completer<void>();
    var appBuilt = false;
    await tester.pumpWidget(AppBootstrap(
      initialize: () => initialization.future,
      readyBuilder: (_) {
        appBuilt = true;
        return const SizedBox.shrink();
      },
    ));
    expect(find.text('SmartDose'), findsOneWidget);
    expect(find.text('Starting…'), findsOneWidget);
    expect(appBuilt, isFalse);
    await tester.pumpWidget(const SizedBox.shrink());
  });

  testWidgets('opens the real app only after initialization succeeds',
      (tester) async {
    final initialization = Completer<void>();
    await tester.pumpWidget(AppBootstrap(
      initialize: () => initialization.future,
      readyBuilder: readyApp,
    ));
    expect(find.text('App is ready'), findsNothing);
    initialization.complete();
    await tester.pump();
    expect(find.text('App is ready'), findsOneWidget);
    expect(find.text('Starting…'), findsNothing);
  });

  testWidgets('initialization failure shows retry and can recover',
      (tester) async {
    var attempts = 0;
    await tester.pumpWidget(AppBootstrap(
      initialize: () async {
        if (++attempts == 1) throw StateError('Simulated native channel error');
      },
      readyBuilder: readyApp,
    ));
    await tester.pump();
    expect(find.text('We couldn’t start SmartDose.'), findsOneWidget);
    expect(find.text('Retry'), findsOneWidget);
    await tester.tap(find.text('Retry'));
    await tester.pump();
    expect(attempts, 2);
    expect(find.text('App is ready'), findsOneWidget);
  });

  testWidgets('retry after timeout reuses the pending native call',
      (tester) async {
    final initialization = Completer<void>();
    var attempts = 0;
    await tester.pumpWidget(AppBootstrap(
      initialize: () {
        attempts++;
        return initialization.future;
      },
      readyBuilder: readyApp,
      startupTimeout: const Duration(milliseconds: 100),
    ));
    await tester.pump(const Duration(milliseconds: 150));
    expect(find.text('Retry'), findsOneWidget);
    await tester.tap(find.text('Retry'));
    await tester.pump();
    expect(attempts, 1);
    expect(find.text('Starting…'), findsOneWidget);
    initialization.complete();
    await tester.pump();
    expect(find.text('App is ready'), findsOneWidget);
  });

  testWidgets('late initialization result does not update a disposed startup',
      (tester) async {
    final initialization = Completer<void>();
    await tester.pumpWidget(AppBootstrap(
      initialize: () => initialization.future,
      readyBuilder: readyApp,
    ));
    await tester.pumpWidget(const SizedBox.shrink());
    initialization.completeError(StateError('Late platform failure'));
    await tester.pump();
    expect(tester.takeException(), isNull);
  });
}
