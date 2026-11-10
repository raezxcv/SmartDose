import 'package:cloud_firestore/cloud_firestore.dart';

/// The actual occurrence on [day], or null when this schedule is not due.
/// Recurrence starts on the stored date; inactive and unknown frequencies
/// never generate doses.
DateTime? scheduledDoseForDay(Map<String, dynamic> schedule, DateTime day) {
  if (schedule['isActive'] == false) return null;
  final stored = schedule['scheduledTime'];
  if (stored is! Timestamp) return null;
  final start = stored.toDate();
  final startDay = DateTime(start.year, start.month, start.day);
  final target = DateTime(day.year, day.month, day.day);
  if (target.isBefore(startDay)) return null;
  final frequency =
      (schedule['frequency'] as String? ?? 'Daily').trim().toLowerCase();
  final due = switch (frequency) {
    'daily' => true,
    'weekly' => target.weekday == startDay.weekday,
    'once' => target == startDay,
    _ => false,
  };
  return due
      ? DateTime(day.year, day.month, day.day, start.hour, start.minute)
      : null;
}
