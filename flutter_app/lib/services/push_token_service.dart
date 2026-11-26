import 'dart:async';
import 'package:cloud_firestore/cloud_firestore.dart';

/// Session-scoped FCM registrations; notification details stay behind app auth.
class PushTokenService {
  final FirebaseFirestore firestore;
  final Future<bool> Function() requestPermission;
  final Future<String?> Function() getToken;
  final Future<void> Function() deleteToken;
  final Future<String> Function() installationId;
  final Stream<String> tokenChanges;
  final String platform;
  final Duration timeout;
  StreamSubscription<String>? _refresh;
  DocumentReference<Map<String, dynamic>>? _registration;
  int _generation = 0;
  String? _uid;
  Future<void> _cleanup = Future<void>.value();
  PushTokenService(
      {required this.firestore,
      required this.requestPermission,
      required this.getToken,
      required this.deleteToken,
      required this.installationId,
      required this.tokenChanges,
      required this.platform,
      this.timeout = const Duration(seconds: 8)});

  bool get isRegistered => _registration != null;

  Future<void> ensureRegistered(String uid) async {
    if (_uid == uid && _registration != null) return;
    await start(uid);
  }

  Future<void> start(String uid) async {
    final generation = ++_generation;
    _uid = null;
    await _clearRegistration();
    if (generation != _generation) return;
    _uid = uid;
    try {
      // Never cut off the OS permission prompt with an RPC timeout.
      if (!await requestPermission() || generation != _generation) {
        return;
      }
      _refresh = tokenChanges.listen((token) {
        unawaited(_save(uid, token, generation).catchError((Object _) {}));
      }, onError: (Object _) {});
      final token = await getToken().timeout(timeout);
      if (token != null) await _save(uid, token, generation);
    } catch (_) {
      // Permission, Play Services or network errors never prevent startup/login.
    }
  }

  Future<void> _save(String uid, String token, int generation) async {
    if (generation != _generation || uid != _uid || token.isEmpty) return;
    final id = await installationId().timeout(timeout);
    if (generation != _generation || uid != _uid) return;
    if (!RegExp(r'^[A-Za-z0-9_-]{1,100}$').hasMatch(id)) return;
    _registration =
        firestore.collection('pushTokens').doc(uid).collection('items').doc(id);
    await _registration!.set({
      'token': token,
      'platform': platform,
      'updatedAt': FieldValue.serverTimestamp()
    }).timeout(timeout);
  }

  Future<void> stop() async {
    ++_generation;
    _uid = null;
    await _clearRegistration();
  }

  Future<void> _clearRegistration() {
    final refresh = _refresh;
    _refresh = null;
    final registration = _registration;
    _registration = null;
    _cleanup = _cleanup.then((_) async {
      await refresh?.cancel();
      if (registration != null) {
        try {
          await deleteToken().timeout(timeout);
        } catch (_) {}
        try {
          await registration.delete().timeout(timeout);
        } catch (_) {}
      }
    }).catchError((Object _) {});
    return _cleanup;
  }
}
