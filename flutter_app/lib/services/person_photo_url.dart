/// Resolve a local Pi photo using the current, patient-scoped camera session.
Uri? personPhotoUrl(Map<String, dynamic> device, String patientUid,
    String deviceId, String photoId) {
  if (device['cameraPatientUid'] != patientUid ||
      device['cameraDeviceId'] != deviceId ||
      !RegExp(r'^[a-f0-9]{64}$').hasMatch(photoId)) {
    return null;
  }
  final url = Uri.tryParse(device['cameraStreamUrl'] as String? ?? '');
  final token = url?.queryParameters['token'];
  if (url == null ||
      url.scheme != 'https' ||
      url.host.isEmpty ||
      url.userInfo.isNotEmpty ||
      token == null ||
      token.isEmpty) {
    return null;
  }
  return url.replace(
      path: '/photos/$photoId.jpg',
      queryParameters: {'token': token},
      fragment: '');
}
