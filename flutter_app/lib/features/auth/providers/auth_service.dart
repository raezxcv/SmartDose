import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:firebase_auth/firebase_auth.dart';
import 'package:flutter_facebook_auth/flutter_facebook_auth.dart';
import 'package:google_sign_in/google_sign_in.dart';
import 'package:shared_preferences/shared_preferences.dart';

class AuthService {
  final FirebaseAuth? _providedAuth;
  final FirebaseFirestore? _providedFirestore;
  final GoogleSignIn? _providedGoogleSignIn;
  final Future<void> Function()? _facebookSignOut;
  final Future<void> Function()? _googleSignOut;
  final Duration requestTimeout;
  String? _pendingRegistrationUid;
  String? _pendingRegistrationEmail;
  static Future<UserCredential>? _pendingEmailSignIn;

  AuthService({
    FirebaseAuth? auth,
    FirebaseFirestore? firestore,
    GoogleSignIn? googleSignIn,
    Future<void> Function()? facebookSignOut,
    Future<void> Function()? googleSignOut,
    this.requestTimeout = const Duration(seconds: 12),
  })  : _providedAuth = auth,
        _providedFirestore = firestore,
        _providedGoogleSignIn = googleSignIn,
        _facebookSignOut = facebookSignOut,
        _googleSignOut = googleSignOut;

  FirebaseAuth get _auth => _providedAuth ?? FirebaseAuth.instance;
  FirebaseFirestore get _firestore =>
      _providedFirestore ?? FirebaseFirestore.instance;
  late final GoogleSignIn _googleSignIn =
      _providedGoogleSignIn ?? GoogleSignIn();

  static const rememberSessionKey = 'rememberAuthSession';

  Future<void> _rememberSession(bool remember) async {
    try {
      final preferences =
          await SharedPreferences.getInstance().timeout(requestTimeout);
      await preferences
          .setBool(rememberSessionKey, remember)
          .timeout(requestTimeout);
    } catch (_) {
      // An unavailable local preference must not change the verified role.
    }
  }

  Future<bool> shouldRestoreSession() async {
    try {
      final preferences = await SharedPreferences.getInstance();
      return preferences.getBool(rememberSessionKey) ?? true;
    } catch (_) {
      return true;
    }
  }

  static bool _validRole(String role) =>
      role == 'patient' || role == 'caregiver';

  static Map<String, dynamic> _verifiedProfile(Map<String, dynamic>? profile) {
    if (profile == null || !_validRole(profile['role'] as String? ?? '')) {
      throw FirebaseAuthException(code: 'profile-unavailable');
    }
    return profile;
  }

  User? get currentUser => _auth.currentUser;
  Stream<User?> get authStateChanges => _auth.authStateChanges();

  // ─── Error Helpers ────────────────────────────────────────────────────────

  /// Converts Firebase Auth error codes into friendly messages.
  static String _friendlyAuthError(String code) {
    switch (code) {
      case 'user-not-found':
        return 'No account found with this email. Please check and try again.';
      case 'wrong-password':
      case 'invalid-credential':
        return 'Incorrect email or password. Please try again.';
      case 'invalid-email':
        return 'The email address is not valid. Please check and try again.';
      case 'user-disabled':
        return 'This account has been disabled. Please contact support.';
      case 'email-already-in-use':
        return 'An account with this email already exists. Try logging in instead.';
      case 'weak-password':
        return 'Password is too weak. Use at least 8 characters with letters and numbers.';
      case 'operation-not-allowed':
        return 'This sign-in method is not enabled. Please contact support.';
      case 'too-many-requests':
        return 'Too many failed attempts. Please wait a moment and try again.';
      case 'network-request-failed':
        return 'No internet connection. Please check your network and try again.';
      case 'requires-recent-login':
        return 'For security, please log out and log back in to continue.';
      case 'account-exists-with-different-credential':
        return 'An account already exists with this email using a different sign-in method.';
      case 'profile-unavailable':
        return 'Your account profile could not be loaded. Check your connection and try again.';
      default:
        return 'Something went wrong. Please try again.';
    }
  }

  /// Converts Firestore / generic errors into friendly messages.
  static String _friendlyGenericError(Object e) {
    final msg = e.toString().toLowerCase();
    if (msg.contains('permission-denied') ||
        msg.contains('permission denied')) {
      return 'Your account does not have permission to complete this action. Please try again.';
    }
    if (msg.contains('network') ||
        msg.contains('unavailable') ||
        msg.contains('failed to connect')) {
      return 'No internet connection. Please check your network and try again.';
    }
    if (msg.contains('timeout')) {
      return 'The request timed out. Please check your connection and try again.';
    }
    if (msg.contains('not-found') || msg.contains('not found')) {
      return 'Your profile could not be found. Please try logging in again.';
    }
    return 'Something went wrong. Please try again later.';
  }

  // ─── Sign Up ──────────────────────────────────────────────────────────────

  /// Sign Up new user with full personal profile.
  /// Returns null on success or an error message string.
  Future<String?> signUp({
    required String email,
    required String password,
    required String name,
    String role = 'patient',
    String? phone,
    String? dateOfBirth,
    String? gender,
    String? address,
  }) async {
    if (!_validRole(role)) return 'Choose Patient or Caregiver to continue.';
    try {
      User user;
      if (_pendingRegistrationUid != null &&
          _pendingRegistrationEmail == email &&
          _auth.currentUser?.uid == _pendingRegistrationUid) {
        user = _auth.currentUser!;
      } else {
        final credential = await _auth.createUserWithEmailAndPassword(
          email: email,
          password: password,
        );
        user = credential.user!;
        _pendingRegistrationUid = user.uid;
        _pendingRegistrationEmail = email;
      }
      final String uid = user.uid;
      await user.updateDisplayName(name);

      final String nowIso = DateTime.now().toIso8601String();

      final batch = _firestore.batch();
      batch.set(
          _firestore.collection('users').doc(uid),
          {
            'uid': uid,
            'name': name,
            'email': email,
            'role': role,
            'phone': phone ?? '',
            'dob': dateOfBirth ?? '',
            'dateOfBirth': dateOfBirth ?? '',
            'gender': gender ?? '',
            'address': address ?? '',
            'status': 'active',
            'authProvider': 'email',
            'profilePhotoUrl': '',
            'createdAt': nowIso,
            'updatedAt': nowIso,
          },
          SetOptions(merge: true));

      if (role == 'patient') {
        batch.set(
            _firestore.collection('patients').doc(uid),
            {
              'patientId': uid,
              'name': name,
              'deviceId': '',
              'faceEnrollmentStatus': 'pending',
              'adherencePercent': 0,
              'caregiverIds': [],
              'createdAt': nowIso,
            },
            SetOptions(merge: true));
      }

      await batch.commit().timeout(requestTimeout);
      _pendingRegistrationUid = null;
      _pendingRegistrationEmail = null;
      await _rememberSession(true);

      return null;
    } on FirebaseAuthException catch (e) {
      return _friendlyAuthError(e.code);
    } catch (e) {
      return _friendlyGenericError(e);
    }
  }

  // ─── Sign In (Email/Password) ─────────────────────────────────────────────

  Future<Map<String, dynamic>?> signIn({
    required String email,
    required String password,
    bool rememberSession = true,
  }) async {
    if (_pendingEmailSignIn != null) {
      throw Exception(
          'The previous sign-in is still connecting. Check your internet and try again shortly, or restart the app.');
    }
    try {
      final operation = _auth.signInWithEmailAndPassword(
        email: email,
        password: password,
      );
      _pendingEmailSignIn = operation;
      // A Dart timeout cannot cancel the native Firebase call. Keep the guard
      // until it actually settles so a late response cannot race another login.
      operation.then<void>((_) {
        if (identical(_pendingEmailSignIn, operation)) {
          _pendingEmailSignIn = null;
        }
      }, onError: (Object _, StackTrace __) {
        if (identical(_pendingEmailSignIn, operation)) {
          _pendingEmailSignIn = null;
        }
      });
      final UserCredential cred = await operation.timeout(requestTimeout);
      final String uid = cred.user!.uid;
      final doc = await _firestore
          .collection('users')
          .doc(uid)
          .get(const GetOptions(source: Source.server))
          .timeout(requestTimeout);
      final profile = _verifiedProfile(doc.data());
      await _rememberSession(rememberSession);
      return profile;
    } on FirebaseAuthException catch (e) {
      throw Exception(_friendlyAuthError(e.code));
    } catch (e) {
      throw Exception(_friendlyGenericError(e));
    }
  }

  // ─── Google Sign-In ───────────────────────────────────────────────────────

  Future<Map<String, dynamic>?> signInWithGoogle() async {
    try {
      final GoogleSignInAccount? googleUser = await _googleSignIn.signIn();
      if (googleUser == null) return null;

      final GoogleSignInAuthentication googleAuth =
          await googleUser.authentication;
      final AuthCredential credential = GoogleAuthProvider.credential(
        accessToken: googleAuth.accessToken,
        idToken: googleAuth.idToken,
      );

      final UserCredential cred = await _auth.signInWithCredential(credential);
      final String uid = cred.user!.uid;

      final DocumentSnapshot doc = await _firestore
          .collection('users')
          .doc(uid)
          .get(const GetOptions(source: Source.server))
          .timeout(requestTimeout);

      if (doc.exists) {
        return _verifiedProfile(doc.data() as Map<String, dynamic>?);
      } else {
        return {
          'uid': uid,
          'name': cred.user?.displayName ?? 'User',
          'email': cred.user?.email ?? '',
          'role': 'new_google_user',
          'profilePhotoUrl': cred.user?.photoURL ?? '',
          'authProvider': 'google',
        };
      }
    } on FirebaseAuthException catch (e) {
      throw Exception(_friendlyAuthError(e.code));
    } catch (e) {
      throw Exception(_friendlyGenericError(e));
    }
  }

  // ─── Facebook Sign-In ─────────────────────────────────────────────────────

  /// Sign in with Facebook. Creates Firestore doc if first time.
  /// Returns user data map, or null if cancelled.
  Future<Map<String, dynamic>?> signInWithFacebook() async {
    try {
      // Trigger the Facebook login dialog
      final LoginResult result = await FacebookAuth.instance.login(
        permissions: ['public_profile', 'email'],
      );

      if (result.status == LoginStatus.cancelled) return null;

      if (result.status == LoginStatus.failed) {
        throw Exception(result.message ?? 'Facebook sign-in failed');
      }

      // Get the access token
      final AccessToken accessToken = result.accessToken!;
      final OAuthCredential credential =
          FacebookAuthProvider.credential(accessToken.tokenString);

      // Sign in with Firebase
      final UserCredential cred = await _auth.signInWithCredential(credential);
      final String uid = cred.user!.uid;

      // Fetch Facebook user data for profile photo
      final userData = await FacebookAuth.instance.getUserData(
        fields: 'name,email,picture.width(200)',
      );
      final String? profilePhotoUrl =
          userData['picture']?['data']?['url'] as String?;

      // Check if Firestore doc already exists
      final DocumentSnapshot doc = await _firestore
          .collection('users')
          .doc(uid)
          .get(const GetOptions(source: Source.server))
          .timeout(requestTimeout);

      if (doc.exists) {
        // Returning Facebook user → return existing data
        return _verifiedProfile(doc.data() as Map<String, dynamic>?);
      } else {
        // New Facebook user → route to signup flow with pre-filled data
        return {
          'uid': uid,
          'name': cred.user?.displayName ?? userData['name'] ?? 'User',
          'email': cred.user?.email ?? userData['email'] ?? '',
          'role': 'new_facebook_user',
          'profilePhotoUrl': profilePhotoUrl ?? cred.user?.photoURL ?? '',
          'authProvider': 'facebook',
        };
      }
    } on FirebaseAuthException catch (e) {
      throw Exception(_friendlyAuthError(e.code));
    } catch (e) {
      throw Exception(_friendlyGenericError(e));
    }
  }

  // ─── Complete Google / Facebook Profile ───────────────────────────────────

  Future<String?> completeGoogleUserProfile({
    required String uid,
    required String name,
    required String email,
    String role = 'patient',
    String? phone,
    String? dateOfBirth,
    String? gender,
    String? address,
    String? profilePhotoUrl,
    String authProvider = 'google',
  }) async {
    if (!_validRole(role)) return 'Choose Patient or Caregiver to continue.';
    if (_auth.currentUser?.uid != uid) {
      return 'Sign in again to complete your profile.';
    }
    try {
      final String nowIso = DateTime.now().toIso8601String();

      final batch = _firestore.batch();
      batch.set(
          _firestore.collection('users').doc(uid),
          {
            'uid': uid,
            'name': name,
            'email': email,
            'role': role,
            'phone': phone ?? '',
            'dob': dateOfBirth ?? '',
            'dateOfBirth': dateOfBirth ?? '',
            'gender': gender ?? '',
            'address': address ?? '',
            'status': 'active',
            'authProvider': authProvider,
            'profilePhotoUrl': profilePhotoUrl ?? '',
            'createdAt': nowIso,
            'updatedAt': nowIso,
          },
          SetOptions(merge: true));

      if (role == 'patient') {
        batch.set(
            _firestore.collection('patients').doc(uid),
            {
              'patientId': uid,
              'name': name,
              'deviceId': '',
              'faceEnrollmentStatus': 'pending',
              'adherencePercent': 0,
              'caregiverIds': [],
              'createdAt': nowIso,
            },
            SetOptions(merge: true));
      }

      await batch.commit().timeout(requestTimeout);
      await _rememberSession(true);

      return null;
    } on FirebaseAuthException catch (e) {
      return _friendlyAuthError(e.code);
    } catch (e) {
      return _friendlyGenericError(e);
    }
  }

  // ─── Password Reset ───────────────────────────────────────────────────────

  Future<void> sendPasswordReset(String email) async {
    try {
      await _auth.sendPasswordResetEmail(email: email).timeout(requestTimeout);
    } on FirebaseAuthException catch (error) {
      throw Exception(_friendlyAuthError(error.code));
    } catch (error) {
      throw Exception(_friendlyGenericError(error));
    }
  }

  // ─── Get Role & Profile ───────────────────────────────────────────────────

  Future<String> getUserRole(String uid) async {
    final profile = _verifiedProfile(await getUserProfile(uid));
    return profile['role'] as String;
  }

  /// Fetch user profile data from Firestore.
  Future<Map<String, dynamic>?> getUserProfile(String uid) async {
    try {
      final DocumentSnapshot doc = await _firestore
          .collection('users')
          .doc(uid)
          .get(const GetOptions(source: Source.server))
          .timeout(requestTimeout);
      if (doc.exists && doc.data() != null) {
        return _verifiedProfile(doc.data() as Map<String, dynamic>?);
      }
    } catch (_) {}
    return null;
  }

  /// Real-time stream of user profile data from Firestore.
  Stream<DocumentSnapshot<Map<String, dynamic>>> userProfileStream(String uid) {
    return _firestore.collection('users').doc(uid).snapshots();
  }

  /// Update user profile fields in Firestore.
  Future<void> updateUserProfile(String uid, Map<String, dynamic> data) async {
    data['updatedAt'] = FieldValue.serverTimestamp();
    await _firestore
        .collection('users')
        .doc(uid)
        .set(data, SetOptions(merge: true));
  }

  // ─── Sign Out ─────────────────────────────────────────────────────────────

  Future<void> signOut() async {
    await _auth.signOut().timeout(requestTimeout);
    await Future.wait([
      _ignoreProviderLogout(
          _facebookSignOut ?? () => FacebookAuth.instance.logOut()),
      _ignoreProviderLogout(_googleSignOut ??
          () async {
            await _googleSignIn.signOut();
          }),
    ]);
  }

  Future<void> _ignoreProviderLogout(Future<void> Function() logout) async {
    try {
      await logout().timeout(const Duration(seconds: 2));
    } catch (_) {}
  }
}
