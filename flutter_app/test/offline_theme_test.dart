import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:smartdose/core/theme/app_theme.dart';
import 'package:smartdose/core/theme/theme_provider.dart';
import 'package:smartdose/features/auth/screens/splash_screen.dart';

void main() {
  test('a pending preference read cannot overwrite a newer profile theme',
      () async {
    SharedPreferences.setMockInitialValues({kDarkModePrefKey: false});
    final notifier = ThemeModeNotifier();
    notifier.syncFromFirestore(true);
    await Future<void>.delayed(Duration.zero);
    expect(notifier.state, ThemeMode.dark);
    notifier.dispose();
  });

  for (final mode in [ThemeMode.light, ThemeMode.dark]) {
    testWidgets(
        'bundled fonts and splash render in $mode without downloading fonts',
        (tester) async {
      var finished = false;
      await tester.pumpWidget(MaterialApp(
        theme: AppTheme.lightTheme,
        darkTheme: AppTheme.darkTheme,
        themeMode: mode,
        home: SplashScreen(onFinish: () => finished = true),
      ));
      await tester.pump(const Duration(milliseconds: 2300));
      expect(find.text('SmartDose'), findsOneWidget);
      expect(finished, isTrue);
      expect(tester.takeException(), isNull);
      await tester.pumpWidget(const SizedBox.shrink());
    });
  }
}
