import 'dart:async';
import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:firebase_auth/firebase_auth.dart';
import 'package:firebase_messaging/firebase_messaging.dart';
import 'package:flutter/foundation.dart';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:uuid/uuid.dart';
import 'package:smartdose/services/push_token_service.dart';
import 'package:smartdose/features/dashboard/screens/alerts_tab.dart';

String foregroundAlertMessage(
  String? type, {
  String? compartmentNumber,
  String? stockCount,
}) {
  switch (type) {
    case 'reminder':
      return 'Medication reminder — tap View alerts to confirm your dose.';
    case 'stock':
      if (compartmentNumber != null &&
          compartmentNumber.isNotEmpty &&
          stockCount != null &&
          stockCount.isNotEmpty) {
        return 'Low stock alert (C$compartmentNumber, $stockCount remaining) — tap View alerts to review.';
      }
      return 'Low stock alert — tap View alerts to check compartment stock.';
    case 'emergency':
      return 'Emergency alert — tap View alerts to review.';
    case 'person_detected':
      return 'Person detected near dispenser — tap View alerts to review.';
    case 'dispense':
      return 'Medication dispense update — tap View alerts to review.';
    case 'taken':
      return 'Medication taken confirmed — tap View alerts to review.';
    case 'missed':
      return 'Missed dose alert — tap View alerts to review.';
    default:
      return 'A SmartDose update is available.';
  }
}

class PushNotificationSession extends StatefulWidget {
  final Widget child;
  final GlobalKey<NavigatorState>? navigatorKey;
  const PushNotificationSession(
      {super.key, required this.child, this.navigatorKey});
  @override
  State<PushNotificationSession> createState() =>
      _PushNotificationSessionState();
}

class _PushNotificationSessionState extends State<PushNotificationSession>
    with WidgetsBindingObserver {
  static const MethodChannel _platformChannel =
      MethodChannel('com.smartdose/notifications');
  PushTokenService? _tokens;
  StreamSubscription<User?>? _auth;
  StreamSubscription<RemoteMessage>? _foreground;
  StreamSubscription<RemoteMessage>? _opened;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addObserver(this);
    WidgetsBinding.instance.addPostFrameCallback((_) => _start());
  }

  @override
  void didChangeAppLifecycleState(AppLifecycleState state) {
    if (state == AppLifecycleState.resumed) {
      final uid = FirebaseAuth.instance.currentUser?.uid;
      if (uid != null) {
        unawaited(_tokens?.ensureRegistered(uid).catchError((Object _) {}));
      }
    }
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
        if (message != null) _notice(message, open: true);
      }).catchError((Object _) {}));
    } catch (_) {
      // App startup and medication controls do not depend on messaging support.
    }
  }

  Future<void> _showForegroundSystemNotification(RemoteMessage message) async {
    if (kIsWeb || defaultTargetPlatform != TargetPlatform.android) return;
    final title =
        message.notification?.title ?? 'SmartDose update';
    final body = message.notification?.body ??
        foregroundAlertMessage(
          message.data['type']?.toString(),
          compartmentNumber: message.data['compartmentNumber']?.toString(),
          stockCount: message.data['stockCount']?.toString(),
        );
    try {
      await _platformChannel.invokeMethod<void>('showForegroundNotification', {
        'title': title,
        'body': body,
        'tag': message.data['logId']?.toString() ??
            message.data['type']?.toString() ??
            'smartdose',
      });
    } catch (_) {
      // Native channel failures never block in-app feedback.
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
    unawaited(_showForegroundSystemNotification(message));
    ScaffoldMessenger.maybeOf(context)?.showSnackBar(SnackBar(
        duration: const Duration(seconds: 6),
        content: Text(foregroundAlertMessage(
          message.data['type']?.toString(),
          compartmentNumber: message.data['compartmentNumber']?.toString(),
          stockCount: message.data['stockCount']?.toString(),
        )),
        action: SnackBarAction(label: 'View alerts', onPressed: showAlerts)));
  }

  @override
  void dispose() {
    WidgetsBinding.instance.removeObserver(this);
    unawaited(_auth?.cancel());
    unawaited(_foreground?.cancel());
    unawaited(_opened?.cancel());
    unawaited(_tokens?.stop());
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => widget.child;
}
