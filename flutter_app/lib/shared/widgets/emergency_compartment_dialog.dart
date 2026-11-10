import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:flutter/material.dart';
import 'package:smartdose/services/initial_data_stream.dart';

class EmergencyCompartment {
  const EmergencyCompartment(this.slot, this.medicationName, this.dosage);
  final int slot;
  final String medicationName;
  final String dosage;
}

Future<void> verifyEmergencyCompartment({
  required FirebaseFirestore firestore,
  required String patientUid,
  required String deviceId,
  required EmergencyCompartment selection,
  required Duration timeout,
}) async {
  final doc = await firestore
      .collection('compartments')
      .doc('${deviceId}_comp_${selection.slot}')
      .get(const GetOptions(source: Source.server))
      .timeout(timeout);
  final data = doc.data() ?? {};
  final stock = data['stockCount'];
  if (data['patientUid'] != patientUid ||
      data['deviceId'] != deviceId ||
      data['compartmentNumber'] != selection.slot ||
      (data['medicationName'] as String? ?? '').trim() !=
          selection.medicationName ||
      (data['dosage'] as String? ?? '').trim() != selection.dosage ||
      stock is! num ||
      stock < 1) {
    throw StateError(
        'Inventory changed. Check the medication and select the compartment again.');
  }
}

Future<EmergencyCompartment?> showEmergencyCompartmentDialog(
    BuildContext context,
    {required FirebaseFirestore firestore,
    required String patientUid,
    required String deviceId,
    Duration timeout = const Duration(seconds: 12)}) {
  final stream = withInitialDataDeadline(
      firestore
          .collection('compartments')
          .where('patientUid', isEqualTo: patientUid)
          .where('deviceId', isEqualTo: deviceId)
          .snapshots(),
      timeout: timeout);
  return showDialog<EmergencyCompartment>(
      context: context,
      builder: (_) => _EmergencyCompartmentDialog(
          stream: stream, patientUid: patientUid, deviceId: deviceId));
}

class _EmergencyCompartmentDialog extends StatefulWidget {
  const _EmergencyCompartmentDialog(
      {required this.stream, required this.patientUid, required this.deviceId});
  final Stream<QuerySnapshot<Map<String, dynamic>>> stream;
  final String patientUid;
  final String deviceId;
  @override
  State<_EmergencyCompartmentDialog> createState() =>
      _EmergencyCompartmentDialogState();
}

class _EmergencyCompartmentDialogState
    extends State<_EmergencyCompartmentDialog> {
  int? selected;
  @override
  Widget build(BuildContext context) {
    return StreamBuilder<QuerySnapshot<Map<String, dynamic>>>(
        stream: widget.stream,
        builder: (context, snapshot) {
          final choices = <int, EmergencyCompartment>{};
          for (final doc in snapshot.data?.docs ??
              <QueryDocumentSnapshot<Map<String, dynamic>>>[]) {
            final data = doc.data();
            final raw = data['compartmentNumber'];
            final slot = raw is num ? raw.toInt() : int.tryParse('$raw');
            final name = data['medicationName'];
            final stock = data['stockCount'];
            if (slot == null ||
                slot < 1 ||
                slot > 10 ||
                doc.id != '${widget.deviceId}_comp_$slot' ||
                data['patientUid'] != widget.patientUid ||
                data['deviceId'] != widget.deviceId ||
                name is! String ||
                name.trim().isEmpty ||
                stock is! num ||
                stock < 1) {
              continue;
            }
            choices[slot] = EmergencyCompartment(
                slot, name.trim(), (data['dosage'] as String? ?? '').trim());
          }
          final slots = choices.keys.toList()..sort();
          final choice = choices[selected];
          final colors = Theme.of(context).colorScheme;
          final textTheme = Theme.of(context).textTheme;
          return AlertDialog(
            title: Row(children: [
              Container(
                padding: const EdgeInsets.all(8),
                decoration: BoxDecoration(
                  color: colors.errorContainer,
                  borderRadius: BorderRadius.circular(12),
                ),
                child: Icon(Icons.medication_outlined,
                    color: colors.onErrorContainer),
              ),
              const SizedBox(width: 12),
              const Expanded(child: Text('Emergency dispense')),
            ]),
            content: SizedBox(
              width: 360,
              child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text('Choose a medication', style: textTheme.titleSmall),
                    const SizedBox(height: 4),
                    Text('Select the compartment to dispense one pill.',
                        style: textTheme.bodyMedium),
                    const SizedBox(height: 16),
                    if (snapshot.hasError)
                      const Text(
                          'Could not load inventory. Check the connection and try again.')
                    else if (!snapshot.hasData)
                      const Center(child: CircularProgressIndicator())
                    else if (slots.isEmpty)
                      const Text(
                          'No configured compartments with stock are available.')
                    else
                      Flexible(
                        child: ListView.separated(
                          shrinkWrap: true,
                          itemCount: slots.length,
                          separatorBuilder: (_, __) =>
                              const SizedBox(height: 8),
                          itemBuilder: (context, index) {
                            final slot = slots[index];
                            final item = choices[slot]!;
                            final active = selected == slot;
                            return Material(
                              color: active
                                  ? colors.primaryContainer
                                  : colors.surfaceContainerHighest,
                              borderRadius: BorderRadius.circular(12),
                              child: ListTile(
                                shape: RoundedRectangleBorder(
                                  borderRadius: BorderRadius.circular(12),
                                  side: BorderSide(
                                      color: active
                                          ? colors.primary
                                          : colors.outlineVariant),
                                ),
                                selected: active,
                                leading: CircleAvatar(
                                  backgroundColor:
                                      active ? colors.primary : colors.surface,
                                  foregroundColor: active
                                      ? colors.onPrimary
                                      : colors.onSurface,
                                  child: Text('$slot'),
                                ),
                                title: Text('C$slot - ${item.medicationName}'),
                                subtitle: item.dosage.isEmpty
                                    ? null
                                    : Text(item.dosage),
                                trailing: Icon(active
                                    ? Icons.radio_button_checked
                                    : Icons.radio_button_unchecked),
                                onTap: () => setState(() => selected = slot),
                              ),
                            );
                          },
                        ),
                      ),
                    if (choice != null) ...[
                      const SizedBox(height: 16),
                      Text(
                          'Selected: C${choice.slot} - ${choice.medicationName}',
                          style: textTheme.labelLarge),
                      if (choice.dosage.isNotEmpty)
                        Text(choice.dosage, style: textTheme.bodySmall),
                      const Text('Quantity: 1 pill'),
                    ],
                  ]),
            ),
            actions: [
              TextButton(
                  onPressed: () => Navigator.pop(context),
                  child: const Text('Cancel')),
              FilledButton(
                  onPressed: choice == null
                      ? null
                      : () => Navigator.pop(context, choice),
                  child: const Text('Dispense one pill')),
            ],
          );
        });
  }
}
