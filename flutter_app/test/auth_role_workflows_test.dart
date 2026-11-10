// ignore_for_file: subtype_of_sealed_class
import 'dart:async';

import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:firebase_auth/firebase_auth.dart';
import 'package:flutter/material.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:shared_preferences/shared_preferences.dart';
import 'package:smartdose/features/auth/providers/auth_service.dart';
import 'package:smartdose/features/auth/screens/auth_screen.dart';
import 'package:smartdose/features/auth/screens/signup_step3_screen.dart';
import 'support/memory_firestore.dart';

void main() {
  setUp(() => SharedPreferences.setMockInitialValues({}));

  for (final role in ['patient', 'caregiver']) {
    test('$role login returns the saved role without changing the profile',
        () async {
      final database = MemoryFirestore({
        'users/account': {'uid': 'account', 'role': role, 'name': 'Test User'},
      });
      final auth = _Auth();
      final service = AuthService(auth: auth, firestore: database);
      final profile = await service.signIn(
          email: 'test@example.invalid', password: ' password with spaces ');
      expect(profile!['role'], role);
      expect(auth.password, ' password with spaces ');
      expect(database.writes, isEmpty);
      database.dispose();
    });

    test(
        '$role registration writes the correct role and patient record atomically',
        () async {
      final database = MemoryFirestore({});
      final auth = _Auth();
      final error = await AuthService(auth: auth, firestore: database).signUp(
        email: 'test@example.invalid',
        password: ' password ',
        name: 'Test User',
        role: role,
      );
      expect(error, isNull);
      expect(database.documents['users/account']!['role'], role);
      expect(database.documents.containsKey('patients/account'),
          role == 'patient');
      expect(auth.password, ' password ');
      database.dispose();
    });

    testWidgets('$role can log in through the actual login form',
        (tester) async {
      final service = _ScreenAuth(role);
      String? routedRole;
      tester.view.physicalSize = const Size(420, 900);
      tester.view.devicePixelRatio = 1;
      addTearDown(tester.view.resetPhysicalSize);
      addTearDown(tester.view.resetDevicePixelRatio);
      await tester.pumpWidget(MaterialApp(
          home: AuthScreen(
        authService: service,
        onLoginSuccess: (role, _) => routedRole = role,
        onGoToSignUp: () {},
        onBack: () {},
      )));
      await tester.pumpAndSettle();
      final fields = find.byType(TextFormField);
      await tester.enterText(fields.at(0), 'test@example.invalid');
      await tester.enterText(fields.at(1), ' password ');
      await tester.ensureVisible(find.text('Log in'));
      await tester.tap(find.text('Log in'));
      await tester.pumpAndSettle();
      expect(routedRole, role);
      expect(service.password, ' password ');
      expect(tester.takeException(), isNull);
      await tester.pumpWidget(const SizedBox.shrink());
    });

    testWidgets('$role can submit the signup form with its chosen role',
        (tester) async {
      final service = _ScreenAuth(role);
      VoidCallback? submit;
      String? savedRole;
      await tester.pumpWidget(MaterialApp(
          home: Scaffold(
              body: SignupStep3Screen(
        authService: service,
        role: role,
        name: 'New User',
        phone: '',
        dob: null,
        gender: null,
        address: null,
        initialEmail: 'test@example.invalid',
        initialPassword: ' Password12 ',
        initialConfirmPassword: ' Password12 ',
        onBack: () {},
        onRegisterSubmit: (callback) => submit = callback,
        onSignupSuccess: (role, _) => savedRole = role,
      ))));
      await tester.pumpAndSettle();
      submit!();
      await tester.pumpAndSettle();
      expect(savedRole, role);
      expect(service.registrationRole, role);
      expect(service.password, ' Password12 ');
      expect(tester.takeException(), isNull);
      await tester.pumpWidget(const SizedBox.shrink());
    });
  }

  test('profile read failure never invents a patient role for a caregiver',
      () async {
    final database = MemoryFirestore({});
    final denied = Completer<DocumentSnapshot<Map<String, dynamic>>>();
    database.pendingProfile = denied.future;
    final login = AuthService(auth: _Auth(), firestore: database)
        .signIn(email: 'caregiver@example.invalid', password: 'password');
    denied.completeError(FirebaseException(
        plugin: 'cloud_firestore', code: 'permission-denied'));
    await expectLater(login, throwsException);
    expect(database.writes, isEmpty);
    database.dispose();
  });

  test('missing and unsupported profile roles cannot select a dashboard',
      () async {
    for (final profile in <Map<String, dynamic>?>[
      null,
      {'role': 'administrator'},
      {'name': 'Incomplete'}
    ]) {
      final database =
          MemoryFirestore({if (profile != null) 'users/account': profile});
      await expectLater(
        AuthService(auth: _Auth(), firestore: database)
            .signIn(email: 'test@example.invalid', password: 'password'),
        throwsA(isA<Exception>().having((error) => error.toString(), 'message',
            contains('profile could not be loaded'))),
      );
      database.dispose();
    }
  });

  test('silent profile lookup stops waiting without choosing a role', () async {
    final database = MemoryFirestore({})
      ..pendingProfile =
          Completer<DocumentSnapshot<Map<String, dynamic>>>().future;
    await expectLater(
      AuthService(
              auth: _Auth(),
              firestore: database,
              requestTimeout: const Duration(milliseconds: 10))
          .signIn(email: 'test@example.invalid', password: 'password'),
      throwsException,
    );
    database.dispose();
  });

  test('stalled Firebase login times out and prevents overlapping retries',
      () async {
    final database = MemoryFirestore({
      'users/account': {'role': 'caregiver', 'name': 'Test User'},
    });
    final auth = _Auth()..pendingSignIn = Completer<UserCredential>();
    final service = AuthService(
        auth: auth,
        firestore: database,
        requestTimeout: const Duration(milliseconds: 20));
    await expectLater(
      service.signIn(email: 'test@example.invalid', password: 'password'),
      throwsA(isA<Exception>()
          .having((e) => e.toString(), 'message', contains('timed out'))),
    );
    await expectLater(
      service.signIn(email: 'test@example.invalid', password: 'password'),
      throwsA(isA<Exception>().having(
          (e) => e.toString(), 'message', contains('previous sign-in'))),
    );
    expect(auth.signInCalls, 1);
    auth.pendingSignIn!.complete(_Credential(auth.user));
    await Future<void>.delayed(Duration.zero);
    auth.pendingSignIn = null;
    final result = await service.signIn(
        email: 'test@example.invalid', password: 'password');
    expect(result!['role'], 'caregiver');
    expect(auth.signInCalls, 2);
    database.dispose();
  });

  test(
      'a late Firebase error releases the login guard without an unhandled error',
      () async {
    final database = MemoryFirestore({
      'users/account': {'role': 'patient'}
    });
    final auth = _Auth()..pendingSignIn = Completer<UserCredential>();
    final service = AuthService(
        auth: auth,
        firestore: database,
        requestTimeout: const Duration(milliseconds: 20));
    await expectLater(
        service.signIn(email: 'test@example.invalid', password: 'password'),
        throwsException);
    auth.pendingSignIn!
        .completeError(FirebaseAuthException(code: 'network-request-failed'));
    await Future<void>.delayed(Duration.zero);
    auth.pendingSignIn = null;
    expect(
        (await service.signIn(
            email: 'test@example.invalid', password: 'password'))!['role'],
        'patient');
    database.dispose();
  });

  testWidgets('login form shows a timeout instead of loading forever',
      (tester) async {
    final database = MemoryFirestore({});
    final auth = _Auth()..pendingSignIn = Completer<UserCredential>();
    final service = AuthService(
        auth: auth,
        firestore: database,
        requestTimeout: const Duration(milliseconds: 30));
    tester.view.physicalSize = const Size(420, 900);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    await tester.pumpWidget(MaterialApp(
        home: AuthScreen(
      authService: service,
      onLoginSuccess: (_, __) => fail('A timed-out login must not navigate'),
      onGoToSignUp: () {},
      onBack: () {},
    )));
    await tester.pumpAndSettle();
    await tester.enterText(
        find.byType(TextFormField).at(0), 'test@example.invalid');
    await tester.enterText(find.byType(TextFormField).at(1), 'password');
    await tester.ensureVisible(find.text('Log in'));
    await tester.tap(find.text('Log in'));
    await tester.pump();
    await tester.pump(const Duration(milliseconds: 31));
    await tester.pump();
    expect(
        find.text(
            'The request timed out. Please check your connection and try again.'),
        findsOneWidget);
    expect(find.text('Log in'), findsOneWidget);
    auth.pendingSignIn!
        .completeError(FirebaseAuthException(code: 'network-request-failed'));
    await tester.pump();
    await tester.pumpWidget(const SizedBox.shrink());
    database.dispose();
  });

  test(
      'failed registration batch can retry without creating another auth account',
      () async {
    final database = MemoryFirestore({})
      ..writeError =
          FirebaseException(plugin: 'cloud_firestore', code: 'unavailable');
    final auth = _Auth();
    final service = AuthService(auth: auth, firestore: database);
    Future<String?> register() => service.signUp(
        email: 'test@example.invalid',
        password: 'password',
        name: 'Test',
        role: 'patient');
    expect(await register(), isNotNull);
    expect(database.documents, isEmpty);
    database.writeError = null;
    expect(await register(), isNull);
    expect(auth.createCalls, 1);
    expect(database.documents.keys,
        containsAll(['users/account', 'patients/account']));
    database.dispose();
  });

  test('unsupported signup roles are rejected before creating an account',
      () async {
    final auth = _Auth();
    final service = AuthService(auth: auth);
    expect(
        await service.signUp(
            email: 'test@example.invalid',
            password: 'password',
            name: 'Test',
            role: 'administrator'),
        isNotNull);
    expect(auth.createCalls, 0);
  });

  test('Remember me choice controls restoring the next session', () async {
    final database = MemoryFirestore({
      'users/account': {'role': 'caregiver'}
    });
    final service = AuthService(auth: _Auth(), firestore: database);
    expect(await service.shouldRestoreSession(), isTrue);
    await service.signIn(
        email: 'test@example.invalid',
        password: 'password',
        rememberSession: false);
    expect(await service.shouldRestoreSession(), isFalse);
    await service.signIn(email: 'test@example.invalid', password: 'password');
    expect(await service.shouldRestoreSession(), isTrue);
    database.dispose();
  });

  test('social provider errors cannot prevent Firebase sign out', () async {
    final auth = _Auth();
    var providers = 0;
    final service = AuthService(
      auth: auth,
      facebookSignOut: () async {
        providers++;
        throw StateError('Plugin unavailable');
      },
      googleSignOut: () async {
        providers++;
        throw StateError('Plugin unavailable');
      },
    );
    await service.signOut();
    expect(auth.signedOut, isTrue);
    expect(providers, 2);
  });

  testWidgets(
      'late login errors after leaving the screen do not update disposed widgets',
      (tester) async {
    final service = _ScreenAuth('patient')
      ..pending = Completer<Map<String, dynamic>?>();
    tester.view.physicalSize = const Size(420, 900);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    await tester.pumpWidget(MaterialApp(
        home: AuthScreen(
            authService: service,
            onLoginSuccess: (_, __) => fail('A disposed form cannot navigate'),
            onGoToSignUp: () {},
            onBack: () {})));
    await tester.pumpAndSettle();
    await tester.enterText(
        find.byType(TextFormField).at(0), 'test@example.invalid');
    await tester.enterText(find.byType(TextFormField).at(1), 'password');
    await tester.ensureVisible(find.text('Log in'));
    await tester.tap(find.text('Log in'));
    await tester.pump();
    await tester.pumpWidget(const SizedBox.shrink());
    service.pending!.completeError(Exception('Network failed'));
    await tester.pump();
    expect(tester.takeException(), isNull);
  });

  testWidgets('password reset failure stays visible and supports retry',
      (tester) async {
    final service = _ScreenAuth('patient')
      ..resetError = Exception('No internet connection.');
    tester.view.physicalSize = const Size(420, 900);
    tester.view.devicePixelRatio = 1;
    addTearDown(tester.view.resetPhysicalSize);
    addTearDown(tester.view.resetDevicePixelRatio);
    await tester.pumpWidget(MaterialApp(
        home: AuthScreen(
            authService: service,
            onLoginSuccess: (_, __) {},
            onGoToSignUp: () {},
            onBack: () {})));
    await tester.pumpAndSettle();
    await tester.ensureVisible(find.text('Forgot password?'));
    await tester.tap(find.text('Forgot password?'));
    await tester.pumpAndSettle();
    await tester.enterText(find.byType(TextField).last, 'test@example.invalid');
    await tester.tap(find.text('Send Link'));
    await tester.pumpAndSettle();
    expect(find.text('No internet connection.'), findsOneWidget);
    expect(find.text('Reset Password'), findsOneWidget);
    service.resetError = null;
    await tester.tap(find.text('Send Link'));
    await tester.pumpAndSettle();
    expect(find.text('Reset Password'), findsNothing);
    expect(find.text('Password reset link sent! Check your inbox.'),
        findsOneWidget);
    expect(tester.takeException(), isNull);
    await tester.pumpWidget(const SizedBox.shrink());
  });
}

class _Auth implements FirebaseAuth {
  final _User user = _User();
  String? password;
  int createCalls = 0;
  bool signedOut = false;
  int signInCalls = 0;
  Completer<UserCredential>? pendingSignIn;

  @override
  User? get currentUser => signedOut ? null : user;
  @override
  Future<UserCredential> signInWithEmailAndPassword(
      {required String email, required String password}) async {
    signInCalls++;
    this.password = password;
    if (pendingSignIn != null) return pendingSignIn!.future;
    return _Credential(user);
  }

  @override
  Future<UserCredential> createUserWithEmailAndPassword(
      {required String email, required String password}) async {
    createCalls++;
    this.password = password;
    return _Credential(user);
  }

  @override
  Future<void> signOut() async {
    signedOut = true;
  }

  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _User implements User {
  @override
  String get uid => 'account';
  @override
  Future<void> updateDisplayName(String? displayName) async {}
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _Credential implements UserCredential {
  @override
  final User? user;
  _Credential(this.user);
  @override
  dynamic noSuchMethod(Invocation invocation) => super.noSuchMethod(invocation);
}

class _ScreenAuth extends AuthService {
  final String role;
  String? password;
  String? registrationRole;
  Object? resetError;
  Completer<Map<String, dynamic>?>? pending;
  _ScreenAuth(this.role);
  @override
  Future<Map<String, dynamic>?> signIn(
      {required String email,
      required String password,
      bool rememberSession = true}) async {
    this.password = password;
    if (pending != null) return pending!.future;
    return {'role': role, 'name': 'Test User'};
  }

  @override
  Future<String?> signUp(
      {required String email,
      required String password,
      required String name,
      String role = 'patient',
      String? phone,
      String? dateOfBirth,
      String? gender,
      String? address}) async {
    this.password = password;
    registrationRole = role;
    return null;
  }

  @override
  Future<void> sendPasswordReset(String email) async {
    if (resetError != null) throw resetError!;
  }
}
