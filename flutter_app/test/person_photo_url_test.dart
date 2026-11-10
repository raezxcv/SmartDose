import 'package:flutter_test/flutter_test.dart';
import 'package:smartdose/services/person_photo_url.dart';

void main() {
  final key = 'a' * 64;
  final device = <String, dynamic>{
    'cameraDeviceId': 'SD-0124',
    'cameraPatientUid': 'patient',
    'cameraStreamUrl': 'https://camera.example/stream?token=secret',
  };
  test('builds a photo address from the verified camera session', () {
    final url = personPhotoUrl(device, 'patient', 'SD-0124', key);
    expect(url?.path, '/photos/$key.jpg');
    expect(url?.queryParameters['token'], 'secret');
  });
  test('rejects an incorrect binding, unsafe key, or non-https route', () {
    expect(personPhotoUrl(device, 'other', 'SD-0124', key), isNull);
    expect(personPhotoUrl(device, 'patient', 'other', key), isNull);
    expect(personPhotoUrl(device, 'patient', 'SD-0124', '../secret'), isNull);
    expect(
        personPhotoUrl(
            {...device, 'cameraStreamUrl': 'http://camera/stream?token=x'},
            'patient',
            'SD-0124',
            key),
        isNull);
  });
}
