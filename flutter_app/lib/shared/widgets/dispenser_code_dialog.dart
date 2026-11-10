import 'package:flutter/material.dart';
import 'package:flutter/services.dart';

class DispenserPairingInput {
  final String deviceId;
  final String pin;
  const DispenserPairingInput(this.deviceId, this.pin);
}

Future<DispenserPairingInput?> requestDispenserCode(BuildContext context,
        {String? deviceId}) =>
    showDialog<DispenserPairingInput>(
        context: context,
        builder: (_) => _DispenserCodeDialog(deviceId: deviceId));

class _DispenserCodeDialog extends StatefulWidget {
  final String? deviceId;
  const _DispenserCodeDialog({this.deviceId});
  @override
  State<_DispenserCodeDialog> createState() => _DispenserCodeDialogState();
}

class _DispenserCodeDialogState extends State<_DispenserCodeDialog> {
  final _form = GlobalKey<FormState>();
  late final _serial = TextEditingController(text: widget.deviceId ?? 'SD-');
  final _pin = TextEditingController();
  @override
  void dispose() {
    _serial.dispose();
    _pin.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => AlertDialog(
        title: const Text('Connect dispenser'),
        content: SingleChildScrollView(
            child: Form(
                key: _form,
                child: Column(mainAxisSize: MainAxisSize.min, children: [
                  const Text(
                      'Read the six-digit PAIR PIN under System Info on the physical dispenser. This is separate from the patient’s caregiver QR code.'),
                  const SizedBox(height: 16),
                  TextFormField(
                      controller: _serial,
                      textCapitalization: TextCapitalization.characters,
                      decoration: const InputDecoration(
                          labelText: 'Dispenser serial', hintText: 'SD-0124'),
                      validator: (value) => RegExp(r'^SD-[A-Z0-9]{3,8}$')
                              .hasMatch((value ?? '').trim().toUpperCase())
                          ? null
                          : 'Enter a valid dispenser serial.'),
                  const SizedBox(height: 12),
                  TextFormField(
                      controller: _pin,
                      keyboardType: TextInputType.number,
                      maxLength: 6,
                      inputFormatters: [FilteringTextInputFormatter.digitsOnly],
                      decoration:
                          const InputDecoration(labelText: 'Dispenser LCD PIN'),
                      validator: (value) =>
                          RegExp(r'^\d{6}$').hasMatch(value ?? '')
                              ? null
                              : 'Enter all six digits.'),
                ]))),
        actions: [
          TextButton(
              onPressed: () => Navigator.pop(context),
              child: const Text('Cancel')),
          FilledButton(
              onPressed: () {
                if (_form.currentState!.validate()) {
                  Navigator.pop(
                      context,
                      DispenserPairingInput(
                          _serial.text.trim().toUpperCase(), _pin.text));
                }
              },
              child: const Text('Connect'))
        ],
      );
}
