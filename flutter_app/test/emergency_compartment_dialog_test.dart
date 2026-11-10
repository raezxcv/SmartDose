import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:smartdose/shared/widgets/emergency_compartment_dialog.dart';
import 'support/memory_firestore.dart';

void main() {
  test('refuses to send if the selected medication or owner changed', () async {
    final db = MemoryFirestore({
      'compartments/SD-0124_comp_2': {
        'patientUid': 'p',
        'deviceId': 'SD-0124',
        'compartmentNumber': 2,
        'medicationName': 'Changed medicine',
        'dosage': 'Dose B',
        'stockCount': 2
      },
    });
    await expectLater(
        verifyEmergencyCompartment(
            firestore: db,
            patientUid: 'p',
            deviceId: 'SD-0124',
            selection: const EmergencyCompartment(2, 'Medicine B', 'Dose B'),
            timeout: const Duration(seconds: 1)),
        throwsStateError);
    db.dispose();
  });
  testWidgets('requires an explicit stocked compartment and returns its slot',
      (tester) async {
    final db = MemoryFirestore({
      'compartments/SD-0124_comp_1': {
        'patientUid': 'p',
        'deviceId': 'SD-0124',
        'compartmentNumber': 1,
        'medicationName': 'Medicine A',
        'dosage': 'Dose A',
        'stockCount': 3
      },
      'compartments/SD-0124_comp_2': {
        'patientUid': 'p',
        'deviceId': 'SD-0124',
        'compartmentNumber': 2,
        'medicationName': 'Medicine B',
        'dosage': 'Dose B',
        'stockCount': 2
      },
      'compartments/SD-0124_comp_3': {
        'patientUid': 'p',
        'deviceId': 'SD-0124',
        'compartmentNumber': 3,
        'medicationName': 'Empty',
        'stockCount': 0
      },
    });
    EmergencyCompartment? selection;
    await tester.pumpWidget(MaterialApp(
        home: Scaffold(
            body: Builder(
                builder: (context) => ElevatedButton(
                    onPressed: () async {
                      selection = await showEmergencyCompartmentDialog(context,
                          firestore: db, patientUid: 'p', deviceId: 'SD-0124');
                    },
                    child: const Text('Open'))))));
    await tester.tap(find.text('Open'));
    await tester.pumpAndSettle();
    expect(
        tester
            .widget<FilledButton>(
                find.widgetWithText(FilledButton, 'Dispense one pill'))
            .onPressed,
        isNull);
    expect(find.textContaining('Empty'), findsNothing);
    await tester.tap(find.textContaining('Medicine B').first);
    await tester.pumpAndSettle();
    expect(find.text('Selected: C2 - Medicine B'), findsOneWidget);
    expect(find.text('Quantity: 1 pill'), findsOneWidget);
    await tester.tap(find.text('Dispense one pill'));
    await tester.pumpAndSettle();
    expect(selection?.slot, 2);
    expect(selection?.medicationName, 'Medicine B');
    await tester.pumpWidget(const SizedBox());
    db.dispose();
  });
}
