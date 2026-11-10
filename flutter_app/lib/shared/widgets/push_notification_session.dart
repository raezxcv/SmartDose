import 'dart:async';
import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:firebase_auth/firebase_auth.dart';
import 'package:firebase_messaging/firebase_messaging.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:uuid/uuid.dart';
import 'package:smartdose/services/push_token_service.dart';
import 'package:smartdose/features/dashboard/screens/alerts_tab.dart';

class PushNotificationSession extends StatefulWidget {
  final Widget child;
  final GlobalKey<NavigatorState>? navigatorKey;
  const PushNotificationSession(
      {super.key, required this.child, this.navigatorKey});
  @override
  State<PushNotificationSession> createState() =>
      _PushNotificationSessionState();
}

class _PushNotificationSessionState extends State<PushNotificationSession> {
  PushTokenService? _tokens;
  StreamSubscription<User?>? _auth;
  StreamSubscription<RemoteMessage>? _foreground;
  StreamSubscription<RemoteMessage>? _opened;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) => _start());
  }

  Future<String> _installation() async {
    final prefs = await SharedPreferences.getInstance();
    final existing = prefs.getString('pushInstallationId');
    if (existing != null) return existing;
    final id = const Uuid().v4();
    await prefs.setString('pushInstallationId', id);
    return id;
  }

  void _start() {
    if (!mounted ||
        kIsWeb ||
        ![TargetPlatform.android, TargetPlatform.iOS]
            .contains(defaultTargetPlatform)) {
      return;
    }
    try {
      final messaging = FirebaseMessaging.instance;
      final tokens = PushTokenService(
          firestore: FirebaseFirestore.instance,
          requestPermission: () async {
            final settings = await messaging.requestPermission();
            return settings.authorizationStatus ==
                    AuthorizationStatus.authorized ||
                settings.authorizationStatus == AuthorizationStatus.provisional;
          },
          getToken: messaging.getToken,
          deleteToken: messaging.deleteToken,
          installationId: _installation,
          tokenChanges: messaging.onTokenRefresh,
          platform: defaultTargetPlatform.name);
      _tokens = tokens;
      _auth = FirebaseAuth.instance.authStateChanges().listen((user) {
        unawaited((user == null ? tokens.stop() : tokens.start(user.uid))
            .catchError((Object _) {}));
      });
      _foreground = FirebaseMessaging.onMessage
          .listen((message) => _notice(message, open: false));
      _opened = FirebaseMessaging.onMessageOpenedApp
          .listen((message) => _notice(message, open: true));
      unawaited(messaging.getInitialMessage().then((message) {
        if (message != null) _notice(message, open: false);
      }).catchError((Object _) {}));
    } catch (_) {
      // App startup and medication controls do not depend on messaging support.
    }
  }

  void _notice(RemoteMessage message, {required bool open}) {
    if (!mounted ||
        message.data['recipientUid'] !=
            FirebaseAuth.instance.currentUser?.uid) {
      return;
    }
    final patientUid = message.data['patientUid'];
    if (patientUid == null || patientUid.isEmpty) return;
    void showAlerts() {
      if (mounted &&
          message.data['recipientUid'] ==
              FirebaseAuth.instance.currentUser?.uid) {
        final navigator = widget.navigatorKey?.currentState ??
            (widget.navigatorKey == null ? Navigator.of(context) : null);
        navigator?.push(MaterialPageRoute<void>(
            builder: (_) => const PatientAlertsTab()));
      }
    }

    if (open) {
      showAlerts();
      return;
    }
    ScaffoldMessenger.maybeOf(context)?.showSnackBar(SnackBar(
        content: const Text('A SmartDose update is available.'),
        action: SnackBarAction(label: 'View alerts', onPressed: showAlerts)));
  }

  @override
  void dispose() {
    unawaited(_auth?.cancel());
    unawaited(_foreground?.cancel());
    unawaited(_opened?.cancel());
    unawaited(_tokens?.stop());
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => widget.child;
}
