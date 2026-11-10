import 'dart:async';
import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:smartdose/services/medication_schedule.dart';
import 'package:smartdose/services/initial_data_stream.dart';

void main() {
  final start = DateTime(2026, 10, 20, 8, 30);
  Map<String, dynamic> schedule(String frequency) => {
        'scheduledTime': Timestamp.fromDate(start),
        'frequency': frequency,
        'isActive': true,
      };
  test('daily doses start on the configured date and retain time of day', () {
    expect(
        scheduledDoseForDay(schedule('Daily'), DateTime(2026, 10, 19)), isNull);
    expect(scheduledDoseForDay(schedule('Daily'), DateTime(2026, 10, 25)),
        DateTime(2026, 10, 25, 8, 30));
  });
  test('weekly doses occur only on the configured weekday after start', () {
    expect(scheduledDoseForDay(schedule('Weekly'), DateTime(2026, 10, 21)),
        isNull);
    expect(scheduledDoseForDay(schedule('Weekly'), DateTime(2026, 10, 13)),
        isNull);
    expect(scheduledDoseForDay(schedule('Weekly'), DateTime(2026, 10, 27)),
        DateTime(2026, 10, 27, 8, 30));
  });
  test('once does not repeat, and inactive or unknown schedules create no dose',
      () {
    expect(scheduledDoseForDay(schedule('Once'), start), start);
    expect(
        scheduledDoseForDay(
            schedule('Once'), start.add(const Duration(days: 1))),
        isNull);
    expect(
        scheduledDoseForDay({...schedule('Daily'), 'isActive': false}, start),
        isNull);
    expect(scheduledDoseForDay(schedule('Unknown'), start), isNull);
    expect(scheduledDoseForDay({'frequency': 'Daily'}, start), isNull);
  });
  testWidgets('silent initial data times out, but later data can recover',
      (tester) async {
    final source = StreamController<int>();
    final values = <int>[];
    final errors = <Object>[];
    final subscription = withInitialDataDeadline(source.stream,
            timeout: const Duration(seconds: 1))
        .listen(values.add, onError: errors.add);
    await tester.pump(const Duration(seconds: 1));
    expect(errors.single, isA<TimeoutException>());
    source.add(7);
    await tester.pump();
    expect(values, [7]);
    await tester.pump(const Duration(hours: 1));
    expect(errors, hasLength(1));
    unawaited(subscription.cancel());
    await tester.pump();
    unawaited(source.close());
    await tester.pump();
  });
  testWidgets(
      'an empty closed connection reports failure instead of empty data',
      (tester) async {
    final errors = <Object>[];
    final subscription = withInitialDataDeadline(const Stream<int>.empty())
        .listen((_) {}, onError: errors.add);
    await tester.pump();
    expect(errors.single, isA<StateError>());
    unawaited(subscription.cancel());
    await tester.pump();
  });
  testWidgets('cancelling initial load cancels its deadline', (tester) async {
    final source = StreamController<int>();
    final errors = <Object>[];
    final subscription = withInitialDataDeadline(source.stream,
            timeout: const Duration(seconds: 1))
        .listen((_) {}, onError: errors.add);
    unawaited(subscription.cancel());
    await tester.pump();
    await tester.pump(const Duration(seconds: 2));
    expect(errors, isEmpty);
    unawaited(source.close());
    await tester.pump();
  });
}
