import 'dart:async';
import 'dart:convert';
import 'package:firebase_auth/firebase_auth.dart';
import 'package:http/http.dart' as http;

/// The server verifies the physical LCD code and patient-approved relationship.
/// Client credentials never grant themselves hardware access.
class DeviceProvisioningService {
  final Future<String?> Function()? tokenProvider;
  final http.Client Function()? clientFactory;
  final Duration timeout;
  DeviceProvisioningService(
      {this.tokenProvider,
      this.clientFactory,
      this.timeout = const Duration(seconds: 20)});

  Future<Map<String, dynamic>> claim(
      {required String deviceId,
      required String patientUid,
      required String pin}) async {
    if (!RegExp(r'^SD-[A-Z0-9]{3,8}$').hasMatch(deviceId) ||
        !RegExp(r'^\d{6}$').hasMatch(pin) ||
        patientUid.isEmpty) {
      throw StateError('Enter the dispenser serial and six-digit LCD PIN.');
    }
    final token = await (tokenProvider?.call() ??
            FirebaseAuth.instance.currentUser?.getIdToken() ??
            Future<String?>.value())
        .timeout(timeout);
    if (token == null || token.isEmpty) {
      throw StateError('Sign in before connecting a dispenser.');
    }
    final client = clientFactory?.call() ?? http.Client();
    try {
      final response = await client
          .post(
              Uri.https(
                  'us-central1-smart-pill-dispenser-baa02.cloudfunctions.net',
                  '/claimDispenserWithCode'),
              headers: {
                'Authorization': 'Bearer $token',
                'Content-Type': 'application/json'
              },
              body: jsonEncode({
                'data': {
                  'deviceId': deviceId,
                  'patientUid': patientUid,
                  'pin': pin
                }
              }))
          .timeout(timeout);
      Map<String, dynamic> body;
      try {
        body = jsonDecode(response.body) as Map<String, dynamic>;
      } catch (_) {
        throw StateError(
            'The dispenser linking service is unavailable. Try again later.');
      }
      if (response.statusCode != 200 || body['error'] != null) {
        final error = body['error'];
        final message = error is Map ? error['message'] : null;
        throw StateError(message is String && message.length <= 300
            ? message
            : 'Could not verify the LCD code. Check the code and patient access.');
      }
      final result = body['result'] ?? body['data'];
      if (result is! Map ||
          result['deviceId'] != deviceId ||
          result['patientUid'] != patientUid) {
        throw StateError(
            'The linking service returned a different patient or device.');
      }
      return Map<String, dynamic>.from(result);
    } on TimeoutException {
      throw StateError(
          'Linking took too long. Refresh device status before retrying the same LCD code.');
    } finally {
      client.close();
    }
  }
}
