import 'dart:async';
import 'dart:ui' as ui;
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:firebase_auth/firebase_auth.dart';
import 'package:gal/gal.dart';
import 'package:qr_flutter/qr_flutter.dart';
import 'package:lucide_icons_flutter/lucide_icons.dart';
import '../services/pairing_service.dart';
import 'linked_account_screen.dart';
import 'connection_requests_screen.dart';
import 'package:smartdose/shared/widgets/smartdose_loading.dart';
import 'package:smartdose/shared/widgets/app_avatar.dart';

class PairCaregiverScreen extends StatefulWidget {
  final PairingService? pairingService;
  final String? Function()? currentUserUid;
  final String? patientName;
  final String? patientEmail;
  final Duration loadTimeout;

  const PairCaregiverScreen({
    super.key,
    this.pairingService,
    this.currentUserUid,
    this.patientName,
    this.patientEmail,
    this.loadTimeout = const Duration(seconds: 12),
  });

  @override
  State<PairCaregiverScreen> createState() => _PairCaregiverScreenState();
}

class _PairCaregiverScreenState extends State<PairCaregiverScreen> {
  final PairingService _defaultPairingService = PairingService();
  PairingService get _pairingService =>
      widget.pairingService ?? _defaultPairingService;
  String? _uid;
  String get _userName =>
      widget.patientName ??
      (widget.currentUserUid != null
          ? 'Patient'
          : FirebaseAuth.instance.currentUser?.displayName ?? 'Patient');
  String get _userEmail =>
      widget.patientEmail ??
      (widget.currentUserUid != null
          ? ''
          : FirebaseAuth.instance.currentUser?.email ?? '');

  PairingTokenModel? _currentToken;
  bool _isLoading = false;
  Timer? _timer;
  final ValueNotifier<int> _secondsRemaining = ValueNotifier<int>(600);

  Stream<List<Map<String, dynamic>>>? _pendingRequestsStream;
  StreamSubscription<List<Map<String, dynamic>>>? _caregiverSubscription;
  StreamSubscription<User?>? _authSubscription;
  Timer? _connectionDeadline;
  List<Map<String, dynamic>> _caregivers = [];
  bool _checkingConnection = true;
  String? _connectionError;
  String? _tokenError;
  int _accountGeneration = 0;
  int _tokenGeneration = 0;

  @override
  void initState() {
    super.initState();
    _loadConnection();
    if (widget.currentUserUid == null) {
      _authSubscription =
          FirebaseAuth.instance.authStateChanges().listen((user) {
        if (mounted && user?.uid != _uid) _loadConnection();
      });
    }
  }

  @override
  void didUpdateWidget(PairCaregiverScreen oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (widget.pairingService != oldWidget.pairingService ||
        (widget.currentUserUid?.call() ?? _uid) != _uid) {
      _loadConnection();
    }
  }

  void _loadConnection() {
    final generation = ++_accountGeneration;
    _tokenGeneration++;
    _caregiverSubscription?.cancel();
    _connectionDeadline?.cancel();
    _timer?.cancel();
    final uid = widget.currentUserUid != null
        ? widget.currentUserUid!()
        : FirebaseAuth.instance.currentUser?.uid;
    setState(() {
      _uid = uid;
      _caregivers = [];
      _checkingConnection = uid != null && uid.isNotEmpty;
      _connectionError = null;
      _currentToken = null;
      _tokenError = null;
      _isLoading = false;
      _pendingRequestsStream = uid == null || uid.isEmpty
          ? null
          : _pairingService.getPendingRequestsStream(uid);
    });
    if (uid == null || uid.isEmpty) return;
    _connectionDeadline = Timer(widget.loadTimeout, () {
      _failConnection(generation,
          'Checking your caregiver connection took too long. Check your internet connection and try again.');
    });
    try {
      _caregiverSubscription =
          _pairingService.getConnectedCaregiversStream(uid).listen((pairings) {
        if (!mounted || generation != _accountGeneration) return;
        _connectionDeadline?.cancel();
        final active =
            pairings.where((pair) => pair['status'] == 'active').toList();
        setState(() {
          _checkingConnection = false;
          _connectionError = null;
          _caregivers = active;
          if (active.isNotEmpty) {
            _tokenGeneration++;
            _timer?.cancel();
            _currentToken = null;
            _isLoading = false;
          }
        });
        if (active.isEmpty &&
            _currentToken == null &&
            !_isLoading &&
            _tokenError == null) {
          _generateNewToken();
        }
      }, onError: (Object error) {
        _failConnection(generation,
            'Could not check your caregiver connection. Sign in again or check your internet connection, then try again.');
      });
    } catch (_) {
      _failConnection(generation,
          'Could not check your caregiver connection. Check your internet connection and try again.');
    }
  }

  void _failConnection(int generation, String message) {
    if (!mounted || generation != _accountGeneration) return;
    _accountGeneration++;
    _tokenGeneration++;
    _connectionDeadline?.cancel();
    _caregiverSubscription?.cancel();
    _timer?.cancel();
    setState(() {
      _checkingConnection = false;
      _connectionError = message;
      _currentToken = null;
      _isLoading = false;
    });
  }

  @override
  void dispose() {
    _timer?.cancel();
    _accountGeneration++;
    _tokenGeneration++;
    _connectionDeadline?.cancel();
    _caregiverSubscription?.cancel();
    _authSubscription?.cancel();
    _secondsRemaining.dispose();
    super.dispose();
  }

  void _startTimer(DateTime expiresAt) {
    _timer?.cancel();
    _secondsRemaining.value =
        expiresAt.difference(DateTime.now()).inSeconds.clamp(0, 600).toInt();
    _timer = Timer.periodic(const Duration(seconds: 1), (timer) {
      if (_secondsRemaining.value > 0) {
        _secondsRemaining.value--;
      } else {
        timer.cancel();
      }
    });
  }

  String _formatTimer(int seconds) {
    final m = (seconds / 60).floor().toString().padLeft(2, '0');
    final s = (seconds % 60).toString().padLeft(2, '0');
    return '$m:$s';
  }

  Future<void> _generateNewToken() async {
    final uid = _uid;
    if (uid == null ||
        _checkingConnection ||
        _connectionError != null ||
        _caregivers.isNotEmpty) {
      return;
    }
    final accountGeneration = _accountGeneration;
    final tokenGeneration = ++_tokenGeneration;
    _timer?.cancel();
    setState(() {
      _isLoading = true;
      _currentToken = null;
      _tokenError = null;
    });
    try {
      final token = await _pairingService
          .generatePairingToken(
            patientUid: uid,
            patientName: _userName,
            patientEmail: _userEmail,
          )
          .timeout(widget.loadTimeout);
      if (token.expiresAt.isBefore(DateTime.now())) {
        throw StateError('The pairing code expired before it was ready.');
      }
      if (mounted &&
          accountGeneration == _accountGeneration &&
          tokenGeneration == _tokenGeneration) {
        setState(() {
          _currentToken = token;
          _isLoading = false;
        });
        _startTimer(token.expiresAt);
      }
    } catch (e) {
      if (mounted &&
          accountGeneration == _accountGeneration &&
          tokenGeneration == _tokenGeneration) {
        setState(() {
          _isLoading = false;
          _tokenError = e is FirebaseException && e.code == 'permission-denied'
              ? 'Sign in again as the patient to create your pairing QR code.'
              : 'Could not create your pairing QR code. Check your internet connection and try again.';
        });
      }
    }
  }

  Future<void> _saveQrCode() async {
    final token = _currentToken;
    if (token == null) return;

    try {
      final qrPainter = QrPainter(
        data: token.qrPayload,
        version: QrVersions.auto,
        gapless: true,
        eyeStyle: const QrEyeStyle(
          eyeShape: QrEyeShape.square,
          color: Color(0xFF0F172A),
        ),
        dataModuleStyle: const QrDataModuleStyle(
          dataModuleShape: QrDataModuleShape.square,
          color: Color(0xFF0F172A),
        ),
      );

      // Render onto an explicit opaque white canvas with quiet-zone margins.
      // Barcode scanners (Google ML Kit) decode transparent PNGs as black-on-black,
      // which prevents QR detection unless a solid white background is drawn.
      final recorder = ui.PictureRecorder();
      final canvas = Canvas(recorder, const Rect.fromLTWH(0, 0, 1024, 1024));

      final bgPaint = Paint()..color = const Color(0xFFFFFFFF);
      canvas.drawRect(const Rect.fromLTWH(0, 0, 1024, 1024), bgPaint);

      canvas.save();
      canvas.translate(80, 80);
      qrPainter.paint(canvas, const Size(864, 864));
      canvas.restore();

      final picture = recorder.endRecording();
      final img = await picture.toImage(1024, 1024);
      final picData = await img.toByteData(format: ui.ImageByteFormat.png);
      if (picData == null) {
        throw Exception('Failed to generate QR image bytes');
      }

      final bytes = picData.buffer.asUint8List();
      final fileName =
          'SmartDose_Pairing_${token.pairingCode}_${DateTime.now().millisecondsSinceEpoch}.png';

      // Ensure native gallery permission
      final hasAccess = await Gal.hasAccess();
      if (!hasAccess) {
        final granted = await Gal.requestAccess();
        if (!granted) {
          throw Exception(
              'Storage/Photos permission is required to save QR code to gallery.');
        }
      }

      await Gal.putImageBytes(bytes, name: fileName);

      if (!mounted) return;

      Clipboard.setData(ClipboardData(text: token.pairingCode));

      showDialog(
        context: context,
        builder: (ctx) => AlertDialog(
          shape:
              RoundedRectangleBorder(borderRadius: BorderRadius.circular(24)),
          title: const Row(
            children: [
              Icon(LucideIcons.checkCircle2, color: Color(0xFF00A36C)),
              SizedBox(width: 10),
              Text('QR Code Saved to Gallery',
                  style: TextStyle(fontSize: 18, fontWeight: FontWeight.bold)),
            ],
          ),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              const Text(
                'High-resolution QR code image has been saved directly to your device Photos / Gallery album. The code text has also been copied to your clipboard.',
                style: TextStyle(fontSize: 14, height: 1.4),
              ),
              const SizedBox(height: 14),
              Container(
                width: double.infinity,
                padding: const EdgeInsets.all(12),
                decoration: BoxDecoration(
                  color: const Color(0xFFE8F8F0),
                  borderRadius: BorderRadius.circular(14),
                ),
                child: Column(
                  children: [
                    Text(
                      token.pairingCode,
                      style: const TextStyle(
                        fontSize: 20,
                        fontWeight: FontWeight.bold,
                        letterSpacing: 2,
                        color: Color(0xFF00A36C),
                      ),
                    ),
                    const SizedBox(height: 6),
                    Text(
                      fileName,
                      style: const TextStyle(
                        fontSize: 11,
                        color: Color(0xFF065F46),
                        fontWeight: FontWeight.w500,
                      ),
                      textAlign: TextAlign.center,
                    ),
                  ],
                ),
              ),
              const SizedBox(height: 10),
              const Text(
                'Full 1024x1024 resolution with quiet zones preserved for crystal-clear scanning.',
                style: TextStyle(fontSize: 12, color: Colors.grey),
              ),
            ],
          ),
          actions: [
            ElevatedButton(
              style: ElevatedButton.styleFrom(
                backgroundColor: const Color(0xFF00A36C),
                shape: RoundedRectangleBorder(
                    borderRadius: BorderRadius.circular(14)),
              ),
              onPressed: () => Navigator.pop(ctx),
              child: const Text('OK',
                  style: TextStyle(
                      color: Colors.white, fontWeight: FontWeight.bold)),
            ),
          ],
        ),
      );
    } on GalException catch (ge) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text('Gallery save failed: ${ge.type.message}'),
          backgroundColor: const Color(0xFFEF4444),
        ),
      );
    } catch (e) {
      if (!mounted) return;
      ScaffoldMessenger.of(context).showSnackBar(
        SnackBar(
          content: Text('Failed to save QR code image: $e'),
          backgroundColor: const Color(0xFFEF4444),
        ),
      );
    }
  }

  @override
  Widget build(BuildContext context) {
    const emerald = Color(0xFF00A36C);
    final currentUid = _uid;

    final theme = Theme.of(context);
    final isDark = theme.brightness == Brightness.dark;
    final cardBgColor = theme.cardTheme.color ?? theme.colorScheme.surface;
    final primaryTextColor = theme.colorScheme.onSurface;

    return Scaffold(
      backgroundColor: theme.scaffoldBackgroundColor,
      appBar: AppBar(
        backgroundColor: theme.scaffoldBackgroundColor,
        elevation: 0,
        leading: IconButton(
          icon: Icon(Icons.arrow_back_ios_new_rounded, color: primaryTextColor),
          onPressed: () => Navigator.pop(context),
        ),
        title: Text(
          'Pair Caregiver',
          style: TextStyle(
            color: primaryTextColor,
            fontWeight: FontWeight.bold,
            fontSize: 18,
          ),
        ),
        actions: [
          StreamBuilder<List<Map<String, dynamic>>>(
            stream: _pendingRequestsStream,
            builder: (context, reqSnap) {
              final pendingCount = reqSnap.data?.length ?? 0;
              return GestureDetector(
                onTap: () {
                  Navigator.push(
                    context,
                    MaterialPageRoute(
                      builder: (_) => const ConnectionRequestsScreen(),
                    ),
                  );
                },
                child: Container(
                  width: 44,
                  height: 44,
                  margin: const EdgeInsets.only(right: 16),
                  decoration: BoxDecoration(
                    color: cardBgColor,
                    shape: BoxShape.circle,
                    boxShadow: [
                      BoxShadow(
                        color:
                            Colors.black.withValues(alpha: isDark ? 0.2 : 0.04),
                        blurRadius: 10,
                      ),
                    ],
                  ),
                  child: Stack(
                    alignment: Alignment.center,
                    children: [
                      Icon(LucideIcons.bell, color: primaryTextColor, size: 20),
                      if (pendingCount > 0)
                        Positioned(
                          top: 8,
                          right: 8,
                          child: Container(
                            width: 8,
                            height: 8,
                            decoration: BoxDecoration(
                              color: const Color(0xFFEF4444),
                              shape: BoxShape.circle,
                              border:
                                  Border.all(color: cardBgColor, width: 1.5),
                            ),
                          ),
                        ),
                    ],
                  ),
                ),
              );
            },
          ),
        ],
      ),
      body: currentUid == null || currentUid.isEmpty
          ? const Center(
              child: Text('Please sign in to manage account pairing.'))
          : _checkingConnection
              ? const Center(child: SmartDoseLoading(size: 80))
              : _connectionError != null
                  ? _buildConnectionError()
                  : _caregivers.isNotEmpty
                      ? _buildAlreadyLinkedView(_caregivers.first, theme,
                          isDark, cardBgColor, primaryTextColor, emerald)
                      : _buildPairingQrView(theme, isDark, cardBgColor,
                          primaryTextColor, emerald),
    );
  }

  Widget _buildConnectionError() => Center(
        child: Padding(
          padding: const EdgeInsets.all(24),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              const Text('Could not load pairing',
                  style: TextStyle(fontSize: 20, fontWeight: FontWeight.bold)),
              const SizedBox(height: 12),
              Text(_connectionError!, textAlign: TextAlign.center),
              const SizedBox(height: 18),
              FilledButton(
                  onPressed: _loadConnection, child: const Text('Retry')),
            ],
          ),
        ),
      );

  Widget _buildAlreadyLinkedView(
    Map<String, dynamic> active,
    ThemeData theme,
    bool isDark,
    Color cardBgColor,
    Color primaryTextColor,
    Color emerald,
  ) {
    final secondaryTextColor = primaryTextColor.withValues(alpha: 0.65);
    final caregiverName = active['caregiverName'] ?? 'Caregiver';
    final caregiverEmail = active['caregiverEmail'] ?? '';
    final role = active['role'] ?? 'Primary Caregiver';
    final photoUrl = active['caregiverPhoto'] as String?;

    return SingleChildScrollView(
      padding: const EdgeInsets.symmetric(horizontal: 24, vertical: 24),
      child: Column(
        children: [
          Container(
            padding: const EdgeInsets.all(24),
            decoration: BoxDecoration(
              color: cardBgColor,
              borderRadius: BorderRadius.circular(28),
              boxShadow: [
                BoxShadow(
                  color: Colors.black.withValues(alpha: isDark ? 0.3 : 0.04),
                  blurRadius: 16,
                  offset: const Offset(0, 4),
                ),
              ],
            ),
            child: Column(
              children: [
                Container(
                  width: 72,
                  height: 72,
                  decoration: BoxDecoration(
                    color: isDark
                        ? const Color(0xFF1E2D25)
                        : const Color(0xFFE8F8F0),
                    shape: BoxShape.circle,
                  ),
                  child: Icon(LucideIcons.userCheck, color: emerald, size: 34),
                ),
                const SizedBox(height: 18),
                Text(
                  'Caregiver Connected',
                  style: TextStyle(
                    fontSize: 22,
                    fontWeight: FontWeight.bold,
                    color: primaryTextColor,
                  ),
                  textAlign: TextAlign.center,
                ),
                const SizedBox(height: 8),
                Text(
                  'Your account is currently linked with $caregiverName. Pairing connects a patient and caregiver so they can access the appropriate medication information and features based on their roles.',
                  textAlign: TextAlign.center,
                  style: TextStyle(
                      fontSize: 14, color: secondaryTextColor, height: 1.45),
                ),
                const SizedBox(height: 24),
                Container(
                  padding: const EdgeInsets.all(16),
                  decoration: BoxDecoration(
                    color: isDark
                        ? const Color(0xFF1E1E22)
                        : const Color(0xFFF9FAFB),
                    borderRadius: BorderRadius.circular(20),
                    border: Border.all(
                      color: isDark
                          ? const Color(0xFF27272A)
                          : const Color(0xFFE5E7EB),
                    ),
                  ),
                  child: Row(
                    children: [
                      AppAvatar(
                        name: caregiverName,
                        photoUrl: photoUrl,
                        size: 48,
                      ),
                      const SizedBox(width: 14),
                      Expanded(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(
                              caregiverName,
                              style: TextStyle(
                                  fontSize: 16,
                                  fontWeight: FontWeight.bold,
                                  color: primaryTextColor),
                            ),
                            if (caregiverEmail.isNotEmpty)
                              Text(caregiverEmail,
                                  style: TextStyle(
                                      fontSize: 12, color: secondaryTextColor)),
                            const SizedBox(height: 4),
                            Text(role,
                                style: TextStyle(
                                    fontSize: 12,
                                    fontWeight: FontWeight.bold,
                                    color: emerald)),
                          ],
                        ),
                      ),
                    ],
                  ),
                ),
                const SizedBox(height: 24),
                SizedBox(
                  width: double.infinity,
                  height: 50,
                  child: ElevatedButton.icon(
                    onPressed: () {
                      Navigator.pushReplacement(
                        context,
                        MaterialPageRoute(
                            builder: (_) => LinkedAccountScreen(
                                  isCaregiver: false,
                                  pairingService: widget.pairingService,
                                  currentUserUid: widget.currentUserUid,
                                  loadTimeout: widget.loadTimeout,
                                )),
                      );
                    },
                    icon: const Icon(LucideIcons.userRound,
                        color: Colors.white, size: 18),
                    label: const Text(
                      'Manage Linked Account',
                      style: TextStyle(
                          fontSize: 15,
                          fontWeight: FontWeight.bold,
                          color: Colors.white),
                    ),
                    style: ElevatedButton.styleFrom(
                      backgroundColor: emerald,
                      shape: RoundedRectangleBorder(
                          borderRadius: BorderRadius.circular(16)),
                      elevation: 0,
                    ),
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildPairingQrView(
    ThemeData theme,
    bool isDark,
    Color cardBgColor,
    Color primaryTextColor,
    Color emerald,
  ) {
    return SingleChildScrollView(
      padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 16),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.stretch,
        children: [
          Container(
            width: double.infinity,
            padding: const EdgeInsets.symmetric(horizontal: 24, vertical: 28),
            decoration: BoxDecoration(
              color: isDark ? const Color(0xFF0D3B2E) : const Color(0xFFE6F7F0),
              borderRadius: BorderRadius.circular(28),
            ),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                // Top QR icon — centered via Align
                Align(
                  alignment: Alignment.center,
                  child: Container(
                    width: 72,
                    height: 72,
                    decoration: BoxDecoration(
                      color: Colors.white,
                      borderRadius: BorderRadius.circular(24),
                      boxShadow: [
                        BoxShadow(
                          color: emerald.withValues(alpha: 0.15),
                          blurRadius: 14,
                          offset: const Offset(0, 4),
                        ),
                      ],
                    ),
                    child: Icon(LucideIcons.qrCode, color: emerald, size: 34),
                  ),
                ),
                const SizedBox(height: 18),
                Text(
                  'Your Pairing Code',
                  style: TextStyle(
                    fontSize: 20,
                    fontWeight: FontWeight.w800,
                    color: isDark ? Colors.white : const Color(0xFF0F172A),
                  ),
                  textAlign: TextAlign.center,
                ),
                const SizedBox(height: 8),
                Text(
                  'Show this QR code or share the code below with your caregiver. They will scan or enter it on their device.',
                  textAlign: TextAlign.center,
                  style: TextStyle(
                    fontSize: 13,
                    color: isDark
                        ? Colors.white.withValues(alpha: 0.75)
                        : const Color(0xFF475569),
                    height: 1.4,
                  ),
                ),

                if (_isLoading)
                  const Padding(
                    padding: EdgeInsets.symmetric(vertical: 36),
                    child: SmartDoseLoading(size: 44),
                  )
                else if (_tokenError != null) ...[
                  const SizedBox(height: 20),
                  Text(_tokenError!, textAlign: TextAlign.center),
                  const SizedBox(height: 12),
                  FilledButton.icon(
                    onPressed: _generateNewToken,
                    icon: const Icon(Icons.refresh_rounded),
                    label: const Text('Retry QR code'),
                  ),
                ] else if (_currentToken != null) ...[
                  const SizedBox(height: 20),

                  // QR Code — centered via Align, intrinsic size
                  Align(
                    alignment: Alignment.center,
                    child: Container(
                      padding: const EdgeInsets.all(14),
                      decoration: BoxDecoration(
                        color: Colors.white,
                        borderRadius: BorderRadius.circular(20),
                        boxShadow: [
                          BoxShadow(
                            color: Colors.black.withValues(alpha: 0.06),
                            blurRadius: 12,
                          ),
                        ],
                      ),
                      child: QrImageView(
                        data: _currentToken!.qrPayload,
                        version: QrVersions.auto,
                        size: 180.0,
                        eyeStyle: const QrEyeStyle(
                          eyeShape: QrEyeShape.square,
                          color: Color(0xFF0F172A),
                        ),
                        dataModuleStyle: const QrDataModuleStyle(
                          dataModuleShape: QrDataModuleShape.square,
                          color: Color(0xFF0F172A),
                        ),
                      ),
                    ),
                  ),
                  const SizedBox(height: 16),

                  // Timer Badge — centered via Align + Row with MainAxisSize.min
                  Align(
                    alignment: Alignment.center,
                    child: ValueListenableBuilder<int>(
                      valueListenable: _secondsRemaining,
                      builder: (context, seconds, _) {
                        return Container(
                          padding: const EdgeInsets.symmetric(
                              horizontal: 14, vertical: 6),
                          decoration: BoxDecoration(
                            color:
                                isDark ? const Color(0xFF1E2D25) : Colors.white,
                            borderRadius: BorderRadius.circular(20),
                          ),
                          child: Row(
                            mainAxisSize: MainAxisSize.min,
                            children: [
                              Icon(LucideIcons.timer, size: 14, color: emerald),
                              const SizedBox(width: 6),
                              Text(
                                'Expires in ${_formatTimer(seconds)}',
                                style: TextStyle(
                                  fontSize: 12,
                                  fontWeight: FontWeight.bold,
                                  color: emerald,
                                ),
                              ),
                            ],
                          ),
                        );
                      },
                    ),
                  ),

                  const SizedBox(height: 20),

                  // Human-readable code box — stretches full width
                  Container(
                    padding: const EdgeInsets.symmetric(
                        vertical: 14, horizontal: 16),
                    decoration: BoxDecoration(
                      color: isDark ? const Color(0xFF1E2D25) : Colors.white,
                      borderRadius: BorderRadius.circular(16),
                      border: Border.all(color: emerald.withValues(alpha: 0.3)),
                    ),
                    child: Row(
                      mainAxisAlignment: MainAxisAlignment.center,
                      children: [
                        Text(
                          _currentToken!.pairingCode,
                          style: TextStyle(
                            fontSize: 20,
                            fontWeight: FontWeight.w900,
                            letterSpacing: 2,
                            color:
                                isDark ? Colors.white : const Color(0xFF0F172A),
                          ),
                        ),
                        const SizedBox(width: 12),
                        IconButton(
                          icon:
                              Icon(LucideIcons.copy, size: 18, color: emerald),
                          onPressed: () {
                            Clipboard.setData(ClipboardData(
                                text: _currentToken!.pairingCode));
                            ScaffoldMessenger.of(context).showSnackBar(
                              SnackBar(
                                content: const Text(
                                    'Pairing code copied to clipboard!'),
                                backgroundColor: emerald,
                                duration: const Duration(seconds: 2),
                              ),
                            );
                          },
                          tooltip: 'Copy Code',
                        ),
                      ],
                    ),
                  ),

                  const SizedBox(height: 18),

                  // Action buttons: Save QR and Regenerate
                  Align(
                    alignment: Alignment.center,
                    child: Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        ElevatedButton.icon(
                          onPressed: _saveQrCode,
                          icon: const Icon(LucideIcons.download,
                              size: 16, color: Colors.white),
                          label: const Text(
                            'Save QR',
                            style: TextStyle(
                                fontSize: 13,
                                fontWeight: FontWeight.bold,
                                color: Colors.white),
                          ),
                          style: ElevatedButton.styleFrom(
                            backgroundColor: emerald,
                            elevation: 0,
                            padding: const EdgeInsets.symmetric(
                                horizontal: 18, vertical: 12),
                            shape: RoundedRectangleBorder(
                                borderRadius: BorderRadius.circular(16)),
                          ),
                        ),
                        const SizedBox(width: 12),
                        OutlinedButton.icon(
                          onPressed: _generateNewToken,
                          icon: Icon(LucideIcons.refreshCw,
                              size: 16, color: emerald),
                          label: Text(
                            'Regenerate',
                            style: TextStyle(
                                fontSize: 13,
                                fontWeight: FontWeight.bold,
                                color: emerald),
                          ),
                          style: OutlinedButton.styleFrom(
                            foregroundColor: emerald,
                            side: BorderSide(
                                color: emerald.withValues(alpha: 0.4)),
                            padding: const EdgeInsets.symmetric(
                                horizontal: 18, vertical: 12),
                            shape: RoundedRectangleBorder(
                                borderRadius: BorderRadius.circular(16)),
                          ),
                        ),
                      ],
                    ),
                  ),
                ],
              ],
            ),
          ),
          const SizedBox(height: 20),

          // 1-to-1 Pairing Reminder
          Container(
            padding: const EdgeInsets.all(16),
            decoration: BoxDecoration(
              color: isDark ? const Color(0xFF18221E) : const Color(0xFFF9FAFB),
              borderRadius: BorderRadius.circular(20),
              border: Border.all(
                color:
                    isDark ? const Color(0xFF27272A) : const Color(0xFFE5E7EB),
              ),
            ),
            child: Row(
              children: [
                Icon(LucideIcons.shieldCheck, color: emerald, size: 20),
                const SizedBox(width: 12),
                const Expanded(
                  child: Text(
                    'SmartDose links one patient with one caregiver. Connecting automatically grants your caregiver access to your adherence logs and alerts.',
                    style: TextStyle(fontSize: 12, height: 1.35),
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }
}
