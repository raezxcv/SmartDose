import 'package:flutter_test/flutter_test.dart';
import 'package:smartdose/services/compartment_paths.dart';

void main() {
  test('two physical dispensers never share any of their ten slot documents',
      () {
    final first = {
      for (var slot = 1; slot <= 10; slot++)
        compartmentDocumentId('SD-0124', slot)
    };
    final second = {
      for (var slot = 1; slot <= 10; slot++)
        compartmentDocumentId('SD-0119', slot)
    };
    expect(first.length, 10);
    expect(second.length, 10);
    expect(first.intersection(second), isEmpty);
    expect(first, containsAll(['SD-0124_comp_1', 'SD-0124_comp_10']));
    expect(first.any((id) => RegExp(r'^comp_\d+$').hasMatch(id)), isFalse);
  });

  test('equivalent serial input resolves to the same physical inventory', () {
    expect(compartmentDocumentId(' sd-0124 ', 3),
        compartmentDocumentId('SD-0124', 3));
  });

  test('invalid device or slot cannot target another collection or slot', () {
    expect(
        () => compartmentDocumentId('../compartments', 1), throwsArgumentError);
    expect(() => compartmentDocumentId('', 1), throwsArgumentError);
    expect(() => compartmentDocumentId('SD-0124', 0), throwsRangeError);
    expect(() => compartmentDocumentId('SD-0124', 11), throwsRangeError);
  });
}
