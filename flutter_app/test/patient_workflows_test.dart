// ignore_for_file: subtype_of_sealed_class
import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:firebase_auth/firebase_auth.dart';
import 'package:flutter/material.dart';
import 'package:flutter_riverpod/flutter_riverpod.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:smartdose/features/dashboard/screens/alerts_tab.dart';
import 'package:smartdose/features/dashboard/screens/history_tab.dart';
import 'package:smartdose/features/dashboard/screens/home_tab.dart';
import 'package:smartdose/features/dashboard/screens/profile_tab.dart';
import 'package:smartdose/shared/widgets/smartdose_loading.dart';
import 'support/memory_firestore.dart';

final today = DateTime(2026, 10, 25, 8);
Widget app(Widget child) =>
    ProviderScope(child: MaterialApp(home: Scaffold(body: child)));
Future<void> settle(WidgetTester tester) async {
  for (var i = 0; i < 6; i++) {
    await tester.pump();
  }
}

PatientHomeTab home(MemoryFirestore db, {bool caregiver = false}) =>
    PatientHomeTab(
      displayName: 'Test Patient',
      userInitials: 'TP',
      onGoToMeds: () {},
      onGoToHistory: () {},
      onGoToAlerts: () {},
      onGoToProfile: () {},
      unreadCount: 0,
      firestore: db,
      currentUserUid: () => 'patient-a',
      isCaregiver: caregiver,
      now: () => today,
      loadTimeout: const Duration(seconds: 1),
    );
PatientHistoryTab history(MemoryFirestore db) => PatientHistoryTab(
      firestore: db,
      currentUserUid: () => 'patient-a',
      now: () => today,
      loadTimeout: const Duration(seconds: 1),
    );
Map<String, dynamic> dose(String name, DateTime start,
        {String frequency = 'Daily', bool active = true}) =>
    {
      'patientUid': 'patient-a',
      'deviceId': 'SD-0124',
      'medicationName': name,
      'dosage': 'Entered dose',
      'scheduledTime': Timestamp.fromDate(start),
      'frequency': frequency,
      'isActive': active,
      'compCode': 'C1',
    };

void main() {
  setUp(() {
    SharedPreferences.setMockInitialValues({});
  });
  testWidgets(
      'patient home uses only current dispenser and the earliest actual occurrence',
      (tester) async {
    final db = MemoryFirestore({
      'users/patient-a': {'deviceId': 'SD-0124', 'name': 'Test Patient'},
      'schedules/late': dose('Late medication', DateTime(2026, 10, 1, 12)),
      'schedules/soon': dose('Soon medication', DateTime(2026, 10, 24, 9)),
      'schedules/old': {
        ...dose('Wrong device medication', today),
        'deviceId': 'OLD'
      },
      'compartments/SD-0124_comp_1': {
        'patientUid': 'patient-a',
        'deviceId': 'SD-0124',
        'compartmentNumber': 1,
        'medicationName': '',
        'stockCount': 0
      },
      'compartments/old_comp_1': {
        'patientUid': 'patient-a',
        'deviceId': 'OLD',
        'medicationName': 'Old pill',
        'stockCount': 1
      },
    });
    await tester.pumpWidget(app(home(db)));
    await settle(tester);
    expect(find.text('Wrong device medication'), findsNothing);
    expect(find.textContaining('Low Stock Alert'), findsNothing);
    final texts =
        tester.widgetList<Text>(find.byType(Text)).map((t) => t.data).toList();
    expect(texts.indexOf('Soon medication'), greaterThanOrEqualTo(0));
    expect(texts.indexOf('Soon medication'),
        lessThan(texts.indexOf('Late medication')));
    expect(
        db.queries
            .where((q) => q.path == 'compartments')
            .every((q) => q.filters['deviceId'] == 'SD-0124'),
        isTrue);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox());
    db.dispose();
  });
  testWidgets('new patient can reach My QR Code without a linked dispenser',
      (tester) async {
    final db = MemoryFirestore({
      'users/patient-a': {'name': 'New Patient'}
    });
    await tester.pumpWidget(app(home(db)));
    await settle(tester);
    expect(find.text('My QR\nCode'), findsOneWidget);
    expect(find.byType(SmartDoseLoading), findsNothing);
    expect(db.queries, isEmpty);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox());
    db.dispose();
  });
  testWidgets('patient home stalled inventory shows Retry and recovers',
      (tester) async {
    final db = MemoryFirestore({
      'users/patient-a': {'deviceId': 'SD-0124'}
    })
      ..silentCollections.add('compartments');
    await tester.pumpWidget(app(home(db)));
    await settle(tester);
    await tester.pump(const Duration(seconds: 1));
    await settle(tester);
    expect(find.text('Could not load pill inventory.'), findsOneWidget);
    db.silentCollections.clear();
    await tester.tap(find.text('Retry'));
    await settle(tester);
    expect(find.text('Could not load pill inventory.'), findsNothing);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox());
    db.dispose();
  });
  testWidgets('unpaired caregiver home never reads own account as patient',
      (tester) async {
    final db = MemoryFirestore({});
    await tester.pumpWidget(app(home(db, caregiver: true)));
    await settle(tester);
    expect(db.queries, isEmpty);
    expect(db.profileReads, isEmpty);
    expect(find.byType(SmartDoseLoading), findsNothing);
    await tester.pumpWidget(const SizedBox());
    db.dispose();
  });
  testWidgets('empty history contains no fabricated adherence or comparison',
      (tester) async {
    final db = MemoryFirestore({});
    await tester.pumpWidget(app(history(db)));
    await settle(tester);
    expect(find.text('92%'), findsNothing);
    expect(find.text('+4% vs last week'), findsNothing);
    expect(find.text('0 dose records'), findsOneWidget);
    expect(find.text('—'), findsOneWidget);
    expect(find.text('No records found'), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
    db.dispose();
  });
  testWidgets(
      'unknown event time is labelled and excluded from dated intake statistics',
      (tester) async {
    final db = MemoryFirestore({
      'dispensingLogs/offline': {
        'patientUid': 'patient-a',
        'deviceId': 'SD-0124',
        'medicationName': 'Offline event',
        'status': 'taken',
        'eventTimeKnown': false,
        'timestamp': Timestamp.fromDate(today),
      },
    });
    await tester.pumpWidget(app(history(db)));
    await settle(tester);
    expect(find.text('0 dose records'), findsOneWidget);
    expect(find.text('100%'), findsNothing);
    expect(find.text('Time unknown'), findsNWidgets(2));
    expect(find.text('Offline event'), findsOneWidget);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox());
    db.dispose();
  });
  testWidgets(
      'history respects start date, once, weekly and inactive schedules',
      (tester) async {
    final db = MemoryFirestore({
      'schedules/future': dose('Future start', DateTime(2026, 10, 26, 6)),
      'schedules/once':
          dose('One-time dose', DateTime(2026, 10, 24, 6), frequency: 'Once'),
      'schedules/inactive':
          dose('Inactive dose', DateTime(2026, 10, 18, 6), active: false),
      'schedules/weekly':
          dose('Weekly dose', DateTime(2026, 10, 18, 6), frequency: 'Weekly'),
    });
    await tester.pumpWidget(app(history(db)));
    await settle(tester);
    expect(find.text('Future start'), findsNothing);
    expect(find.text('Inactive dose'), findsNothing);
    expect(find.text('One-time dose'), findsOneWidget);
    expect(find.text('Weekly dose'), findsOneWidget);
    expect(find.text('Unconfirmed'), findsNWidgets(2));
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox());
    db.dispose();
  });
  testWidgets('history load error is visible and Retry preserves filter',
      (tester) async {
    final db = MemoryFirestore({})
      ..streamErrors['dispensingLogs'] = FirebaseException(
          plugin: 'cloud_firestore', code: 'permission-denied');
    await tester.pumpWidget(app(history(db)));
    await settle(tester);
    expect(find.text('Could not load medication history.'), findsOneWidget);
    expect(find.text('No records found'), findsNothing);
    db.streamErrors.clear();
    await tester.tap(find.text('Retry').first);
    await settle(tester);
    expect(find.text('No records found'), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
    db.dispose();
  });
  testWidgets('notification permission failure is visible and Retry recovers',
      (tester) async {
    final db = MemoryFirestore({})
      ..streamErrors['notifications/patient-a/items'] = FirebaseException(
          plugin: 'cloud_firestore', code: 'permission-denied');
    await tester.pumpWidget(app(PatientAlertsTab(
        firestore: db,
        currentUserUid: () => 'patient-a',
        loadTimeout: const Duration(seconds: 1))));
    await settle(tester);
    expect(find.textContaining('Could not load notifications'), findsOneWidget);
    expect(find.text('All caught up!'), findsNothing);
    db.streamErrors.clear();
    await tester.tap(find.text('Retry'));
    await settle(tester);
    expect(find.text('All caught up!'), findsOneWidget);
    await tester.pumpWidget(const SizedBox());
    db.dispose();
  });
  testWidgets('caregiver opens a person alert from their own inbox', (tester) async {
    final db = MemoryFirestore({
      'notifications/caregiver-a/items/person': {
        'title': 'Person detected', 'body': 'Review the photo',
        'type': 'person_detected', 'patientUid': 'patient-a',
        'deviceId': 'SD-0124', 'photoId': 'a' * 64,
        'isRead': false, 'createdAt': Timestamp.fromDate(today),
      },
      'devices/SD-0124': {'cameraPatientUid': 'other-patient'},
    });
    await tester.pumpWidget(app(PatientAlertsTab(
        firestore: db, currentUserUid: () => 'caregiver-a')));
    await settle(tester);
    expect(find.text('Person detected'), findsOneWidget);
    await tester.tap(find.text('Person detected'));
    await settle(tester);
    expect(find.textContaining('Photo unavailable'), findsOneWidget);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox());
    db.dispose();
  });
  testWidgets(
      'mark all read failure stays visible without changing notifications',
      (tester) async {
    final db = MemoryFirestore({
      'notifications/patient-a/items/alert': {
        'title': 'Dose reminder',
        'isRead': false,
        'createdAt': Timestamp.fromDate(today)
      }
    })
      ..writeError = FirebaseException(
          plugin: 'cloud_firestore', code: 'permission-denied');
    await tester.pumpWidget(app(
        PatientAlertsTab(firestore: db, currentUserUid: () => 'patient-a')));
    await settle(tester);
    await tester.tap(find.text('Mark all read'));
    await settle(tester);
    expect(find.textContaining('Could not mark notifications as read'),
        findsOneWidget);
    expect(
        db.documents['notifications/patient-a/items/alert']!['isRead'], false);
    expect(tester.takeException(), isNull);
    db.writeError = null;
    await tester.tap(find.text('Mark all read'));
    await settle(tester);
    expect(
        db.documents['notifications/patient-a/items/alert']!['isRead'], true);
    await tester.pumpWidget(const SizedBox());
    db.dispose();
  });
  testWidgets(
      'history never labels partial, released, failed or unknown outcomes as taken',
      (tester) async {
    final db = MemoryFirestore({
      for (final status in ['partial', 'dispensed', 'failed', 'mystery'])
        'dispensingLogs/$status': {
          'patientUid': 'patient-a',
          'deviceId': 'SD-0124',
          'medicationName': 'Event-$status',
          'status': status,
          'timestamp': Timestamp.fromDate(today),
        },
    });
    await tester.pumpWidget(app(history(db)));
    await settle(tester);
    expect(find.text('Partial Dispense'), findsOneWidget);
    expect(find.text('Dispensed'), findsOneWidget);
    expect(find.text('Failed'), findsOneWidget);
    expect(find.text('Unknown'), findsOneWidget);
    expect(find.text('Taken'), findsNothing);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox());
    db.dispose();
  });
  testWidgets('home preserves actual dispense and intake outcomes',
      (tester) async {
    for (final entry in {
      'partial': 'Partial Dispense',
      'dispensed': 'Dispensed',
      'failed': 'Failed',
      'late': 'Taken Late',
      'mystery': 'Unknown'
    }.entries) {
      final db = MemoryFirestore({
        'users/patient-a': {'deviceId': 'SD-0124'},
        'dispensingLogs/event': {
          'patientUid': 'patient-a',
          'deviceId': 'SD-0124',
          'medicationName': 'Outcome medication',
          'status': entry.key,
          'timestamp': Timestamp.fromDate(today)
        },
      });
      await tester.pumpWidget(app(home(db)));
      await settle(tester);
      expect(find.text(entry.value), findsOneWidget);
      expect(find.text('Dose skipped'), findsNothing);
      expect(find.text('Dose taken'), findsNothing);
      expect(tester.takeException(), isNull);
      await tester.pumpWidget(const SizedBox());
      db.dispose();
    }
  });
  testWidgets('profile preference failure rolls back and a retry persists',
      (tester) async {
    final db = MemoryFirestore({
      'users/patient-a': {
        'name': 'Test Patient',
        'role': 'patient',
        'preferences': {'pushNotifications': true}
      }
    })
      ..writeError = FirebaseException(
          plugin: 'cloud_firestore', code: 'permission-denied');
    await tester.pumpWidget(app(PatientProfileTab(
        firestore: db,
        auth: _Auth(),
        fallbackName: 'Patient',
        onSignOut: () {})));
    await settle(tester);
    await tester.ensureVisible(find.text('Push Notifications'));
    await tester.pumpAndSettle();
    await tester.tap(find.byType(Switch).first);
    await settle(tester);
    expect(
        find.textContaining('Could not save this preference'), findsOneWidget);
    expect(tester.widget<Switch>(find.byType(Switch).first).value, true);
    db.writeError = null;
    ScaffoldMessenger.of(tester.element(find.byType(PatientProfileTab)))
        .hideCurrentSnackBar();
    await tester.pumpAndSettle();
    expect(tester.widget<Switch>(find.byType(Switch).first).value, true,
        reason: 'Retry starts from the saved enabled value.');
    await tester.tap(find.byType(Switch).first);
    await settle(tester);
    expect(db.writes, ['users/patient-a'],
        reason: 'Retry must reach the saved preference write.');
    expect(db.writePayloads.single['preferences.pushNotifications'], false);
    expect(
        (db.documents['users/patient-a']!['preferences']
            as Map)['pushNotifications'],
        false);
    expect(tester.widget<Switch>(find.byType(Switch).first).value, false);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox());
    db.dispose();
  });

  testWidgets(
      'patient confirms dispensed dose from Alerts reminder card while caregiver cannot',
      (tester) async {
    final db = MemoryFirestore({
      'dispensingLogs/dose-1': {
        'patientUid': 'patient-a',
        'deviceId': 'SD-0124',
        'status': 'dispensed',
        'timestamp': Timestamp.fromDate(today),
      },
      'notifications/patient-a/items/reminder_dose-1_r1': {
        'title': 'Medication reminder',
        'body': 'Please take your medication and confirm in SmartDose.',
        'type': 'reminder',
        'patientUid': 'patient-a',
        'sourceLogId': 'dose-1',
        'isRead': false,
        'createdAt': Timestamp.fromDate(today),
      },
      'notifications/caregiver-a/items/reminder_dose-1_r1': {
        'title': 'Medication reminder',
        'body': 'Patient dose not yet confirmed.',
        'type': 'reminder',
        'patientUid': 'patient-a',
        'sourceLogId': 'dose-1',
        'isRead': false,
        'createdAt': Timestamp.fromDate(today),
      },
    });

    // Caregiver inbox must not show patient intake confirmation button.
    await tester.pumpWidget(app(
        PatientAlertsTab(firestore: db, currentUserUid: () => 'caregiver-a')));
    await settle(tester);
    expect(find.text('Mark as Taken'), findsNothing);
    expect(find.text('Waiting for patient to confirm in SmartDose'),
        findsOneWidget);

    // Patient inbox shows the button and marks dispensingLogs/dose-1 taken.
    await tester.pumpWidget(
        app(PatientAlertsTab(firestore: db, currentUserUid: () => 'patient-a')));
    await settle(tester);
    expect(find.text('Mark as Taken'), findsOneWidget);
    await tester.tap(find.text('Mark as Taken'));
    await settle(tester);

    expect(db.documents['dispensingLogs/dose-1']!['status'], 'taken');
    expect(db.documents['dispensingLogs/dose-1']!['patientConfirmedBy'],
        'patient-a');
    expect(
        db.documents['notifications/patient-a/items/reminder_dose-1_r1']![
            'isRead'],
        true);
    expect(find.text('Mark as Taken'), findsNothing);
    expect(find.text('Confirmed taken'), findsOneWidget);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox());
    db.dispose();
  });

  testWidgets(
      'history weekly chart shows breakdown and caregiver detail sheet explains patient confirmation',
      (tester) async {
    final db = MemoryFirestore({
      'dispensingLogs/d1': {
        'patientUid': 'patient-a',
        'deviceId': 'SD-0124',
        'medicationName': 'Losartan',
        'dosage': '50mg',
        'status': 'dispensed',
        'irVerified': true,
        'timestamp': Timestamp.fromDate(today),
      },
      'dispensingLogs/d2': {
        'patientUid': 'patient-a',
        'deviceId': 'SD-0124',
        'medicationName': 'Vitamin D',
        'status': 'taken',
        'patientConfirmedBy': 'patient-a',
        'timestamp': Timestamp.fromDate(today),
      },
      'dispensingLogs/d3': {
        'patientUid': 'patient-a',
        'deviceId': 'SD-0124',
        'medicationName': 'Atorvastatin',
        'status': 'missed',
        'createdAt': Timestamp.fromDate(today),
      },
    });

    // Caregiver view: sees chart breakdown and waiting hint on Dispensed sheet.
    await tester.pumpWidget(app(PatientHistoryTab(
      patientUid: 'patient-a',
      firestore: db,
      currentUserUid: () => 'caregiver-a',
      now: () => today,
    )));
    await settle(tester);

    expect(find.text('33%'), findsOneWidget);
    expect(find.text('3 dose records'), findsOneWidget);
    expect(find.text('1 taken'), findsOneWidget);
    expect(find.text('1 awaiting'), findsOneWidget);
    expect(find.text('1 missed/other'), findsOneWidget);

    await tester.ensureVisible(find.text('Losartan').first);
    await tester.tap(find.text('Losartan').first);
    await settle(tester);
    expect(find.text('Mark as Taken'), findsNothing);
    expect(
        find.text(
            'Waiting for the patient to tap Mark as Taken in their SmartDose app.'),
        findsOneWidget);
    await tester.ensureVisible(find.text('Close'));
    await tester.tap(find.text('Close'));
    await settle(tester);
    await tester.pumpWidget(const SizedBox());
    await tester.pumpAndSettle();

    // Patient view: sees Mark as Taken inside Dispensed detail sheet.
    await tester.pumpWidget(app(PatientHistoryTab(
      firestore: db,
      currentUserUid: () => 'patient-a',
      now: () => today,
    )));
    await settle(tester);
    await tester.ensureVisible(find.text('Losartan').first);
    await tester.tap(find.text('Losartan').first);
    await settle(tester);
    expect(find.text('Mark as Taken'), findsOneWidget);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox());
    db.dispose();
  });

  testWidgets(
      'alerts deduplicate redundant reminders and support read/unread, delete, and clear',
      (tester) async {
    final earlier = today.subtract(const Duration(minutes: 6));
    final latest = today.subtract(const Duration(minutes: 3));
    final db = MemoryFirestore({
      'notifications/patient-a/items/reminder_d1_r1': {
        'title': 'Medication reminder',
        'body': 'Confirm in SmartDose.',
        'type': 'reminder',
        'patientUid': 'patient-a',
        'sourceLogId': 'd1',
        'isRead': false,
        'createdAt': Timestamp.fromDate(earlier),
      },
      'notifications/patient-a/items/reminder_d1_r2': {
        'title': 'Medication reminder',
        'body': 'Confirm in SmartDose.',
        'type': 'reminder',
        'patientUid': 'patient-a',
        'sourceLogId': 'd1',
        'isRead': false,
        'createdAt': Timestamp.fromDate(latest),
      },
      'notifications/patient-a/items/missed_d2': {
        'title': 'Missed dose (C2)',
        'body': 'Not confirmed within 30 minutes.',
        'type': 'missed',
        'patientUid': 'patient-a',
        'sourceLogId': 'd2',
        'isRead': true,
        'createdAt': Timestamp.fromDate(earlier),
      },
    });

    await tester.pumpWidget(app(PatientAlertsTab(
        firestore: db, currentUserUid: () => 'patient-a')));
    await settle(tester);

    // Two redundant reminders for d1 collapse into one card showing ×2.
    expect(find.text('Medication reminder'), findsOneWidget);
    expect(find.text('×2'), findsOneWidget);
    expect(find.text('All (2)'), findsOneWidget);
    expect(find.text('Unread (1)'), findsOneWidget);
    expect(find.text('Read (1)'), findsOneWidget);

    // Toggle reminder group read -> marks both docs read; Unread filter updates.
    await tester.tap(find.byTooltip('Mark as read').first);
    await settle(tester);
    expect(
        db.documents['notifications/patient-a/items/reminder_d1_r1']!['isRead'],
        true);
    expect(
        db.documents['notifications/patient-a/items/reminder_d1_r2']!['isRead'],
        true);
    expect(find.text('Unread (0)'), findsOneWidget);

    // Toggle back to unread -> marks both docs unread.
    await tester.tap(find.byTooltip('Mark as unread').first);
    await settle(tester);
    expect(
        db.documents['notifications/patient-a/items/reminder_d1_r1']!['isRead'],
        false);
    expect(
        db.documents['notifications/patient-a/items/reminder_d1_r2']!['isRead'],
        false);

    // Delete collapsed reminder group -> removes both redundant reminder docs.
    await tester.tap(find.byTooltip('Delete notification').first);
    await settle(tester);
    expect(
        db.documents.containsKey('notifications/patient-a/items/reminder_d1_r1'),
        false);
    expect(
        db.documents.containsKey('notifications/patient-a/items/reminder_d1_r2'),
        false);
    expect(find.text('Missed dose (C2)'), findsOneWidget);

    // Clear all removes the remaining read missed alert after confirmation.
    await tester.tap(find.text('Clear'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Clear all (1)'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Clear all'));
    await tester.pumpAndSettle();
    expect(db.documents.containsKey('notifications/patient-a/items/missed_d2'),
        false);
    expect(find.text('No notifications yet'), findsOneWidget);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox());
    db.dispose();
  });

  testWidgets(
      'history supports deleting single records, detail-sheet delete, and clearing issues or period records',
      (tester) async {
    final db = MemoryFirestore({
      'dispensingLogs/d_taken': {
        'patientUid': 'patient-a',
        'deviceId': 'SD-0124',
        'medicationName': 'Metformin',
        'status': 'taken',
        'irVerified': true,
        'timestamp': Timestamp.fromDate(today),
      },
      'dispensingLogs/d_missed': {
        'patientUid': 'patient-a',
        'deviceId': 'SD-0124',
        'medicationName': 'Atorvastatin',
        'status': 'missed',
        'timestamp': Timestamp.fromDate(today.subtract(const Duration(minutes: 10))),
      },
      'dispensingLogs/d_unknown': {
        'patientUid': 'patient-a',
        'deviceId': 'SD-0124',
        'medicationName': 'Vitamin D',
        'status': 'mystery',
        'timestamp': Timestamp.fromDate(today.subtract(const Duration(minutes: 20))),
      },
    });

    await tester.pumpWidget(app(PatientHistoryTab(
      firestore: db,
      currentUserUid: () => 'patient-a',
      now: () => today,
    )));
    await settle(tester);

    expect(find.text('Metformin'), findsOneWidget);
    expect(find.text('Atorvastatin'), findsOneWidget);
    expect(find.text('Vitamin D'), findsOneWidget);

    // 1. Delete via detail sheet.
    await tester.ensureVisible(find.text('Metformin'));
    await tester.tap(find.text('Metformin'));
    await tester.pumpAndSettle();
    expect(find.text('Delete record'), findsOneWidget);
    await tester.ensureVisible(find.text('Delete record'));
    await tester.tap(find.text('Delete record'));
    await tester.pumpAndSettle();
    await tester.tap(find.widgetWithText(FilledButton, 'Delete'));
    await tester.pumpAndSettle();
    expect(db.documents.containsKey('dispensingLogs/d_taken'), false);
    expect(find.text('Metformin'), findsNothing);

    // 2. Delete via per-card delete button.
    await tester.ensureVisible(find.byTooltip('Delete record').first);
    await tester.tap(find.byTooltip('Delete record').first);
    await tester.pumpAndSettle();
    await tester.tap(find.widgetWithText(FilledButton, 'Delete'));
    await tester.pumpAndSettle();
    expect(db.documents.containsKey('dispensingLogs/d_missed'), false);
    expect(find.text('Atorvastatin'), findsNothing);

    // 3. Delete remaining issue record via Clear -> Clear issues.
    await tester.ensureVisible(find.text('Clear'));
    await tester.tap(find.text('Clear'));
    await tester.pumpAndSettle();
    await tester.tap(find.text('Clear issues (1)'));
    await tester.pumpAndSettle();
    await tester.tap(find.widgetWithText(FilledButton, 'Clear records'));
    await tester.pumpAndSettle();
    expect(db.documents.containsKey('dispensingLogs/d_unknown'), false);
    expect(find.text('No records found'), findsOneWidget);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox());
    db.dispose();
  });
}

class _Auth implements FirebaseAuth {
  @override
  User? get currentUser => _User();
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _User implements User {
  @override
  String get uid => 'patient-a';
  @override
  String? get email => 'patient@example.invalid';
  @override
  String? get photoURL => null;
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}
