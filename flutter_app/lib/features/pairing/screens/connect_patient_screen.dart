import 'package:smartdose/shared/widgets/dispenser_code_dialog.dart';
import 'dart:async';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:firebase_auth/firebase_auth.dart';
import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:mobile_scanner/mobile_scanner.dart';
import 'package:permission_handler/permission_handler.dart';
import 'package:lucide_icons_flutter/lucide_icons.dart';
import '../services/pairing_service.dart';
import 'confirm_pairing_dialog.dart';
import 'linked_account_screen.dart';
import 'package:smartdose/shared/widgets/smartdose_loading.dart';
import 'package:smartdose/shared/widgets/app_avatar.dart';

/// Formatter that automatically capitalizes and formats code as SPD-XXXX-XXXX
class PairingCodeInputFormatter extends TextInputFormatter {
  @override
  TextEditingValue formatEditUpdate(
    TextEditingValue oldValue,
    TextEditingValue newValue,
  ) {
    final raw = newValue.text.toUpperCase();
    // Allow hardware IDs like SD-XXXX or alphanumeric codes
    if (!raw.startsWith('SPD') && !raw.startsWith('SD-')) {
      return newValue.copyWith(text: raw);
    }

    if (raw.startsWith('SPD')) {
      // Remove all non-alphanumeric
      final cleaned = raw.replaceAll(RegExp(r'[^A-Z0-9]'), '');
      final buffer = StringBuffer();
      for (int i = 0; i < cleaned.length && i < 11; i++) {
        if (i == 3 || i == 7) {
          buffer.write('-');
        }
        buffer.write(cleaned[i]);
      }
      final formatted = buffer.toString();
      return TextEditingValue(
        text: formatted,
        selection: TextSelection.collapsed(offset: formatted.length),
      );
    }

    return newValue.copyWith(text: raw);
  }
}

class ConnectPatientScreen extends StatefulWidget {
  final String? patientUid;
  final String? patientName;
  const ConnectPatientScreen({super.key, this.patientUid, this.patientName});

  @override
  State<ConnectPatientScreen> createState() => _ConnectPatientScreenState();
}

class _ConnectPatientScreenState extends State<ConnectPatientScreen> {
  final MobileScannerController _scannerController = MobileScannerController();
  final PairingService _pairingService = PairingService();
  final TextEditingController _manualCodeController = TextEditingController();

  bool _isProcessing = false;
  bool _isScanningLocked = false;
  String? _lastScannedValue;
  DateTime? _lastScannedTime;
  bool _isTorchOn = false;
  bool _hasCameraPermission = false;
  bool _isCheckingPermission = true;

  bool _isCheckingExistingPairing = true;
  Map<String, dynamic>? _existingPairing;

  void _resumeScanning() {
    if (mounted) {
      setState(() {
        _isProcessing = false;
        _isScanningLocked = false;
        _lastScannedValue = null;
      });
      try {
        unawaited(_scannerController.start().catchError((Object _) {}));
      } catch (_) {}
    }
  }

  @override
  void initState() {
    super.initState();
    _checkExistingCaregiverPairing();
    _checkAndRequestCameraPermission();
  }

  Future<void> _checkExistingCaregiverPairing() async {
    // An explicit patient opens this screen to scan their hardware. Their
    // existing caregiver relationship must not block that device scanner.
    if (widget.patientUid?.trim().isNotEmpty == true) {
      if (mounted) setState(() => _isCheckingExistingPairing = false);
      return;
    }
    final uid = FirebaseAuth.instance.currentUser?.uid;
    if (uid == null) {
      if (mounted) setState(() => _isCheckingExistingPairing = false);
      return;
    }

    try {
      final active = await _pairingService.getActivePairingForCaregiver(uid);
      if (mounted) {
        setState(() {
          _existingPairing = active;
          _isCheckingExistingPairing = false;
        });
      }
    } catch (_) {
      if (mounted) setState(() => _isCheckingExistingPairing = false);
    }
  }

  Future<void> _checkAndRequestCameraPermission() async {
    setState(() => _isCheckingPermission = true);
    final status = await Permission.camera.status;

    if (status.isGranted) {
      if (mounted) {
        setState(() {
          _hasCameraPermission = true;
          _isCheckingPermission = false;
        });
      }
    } else {
      final requestStatus = await Permission.camera.request();
      if (mounted) {
        setState(() {
          _hasCameraPermission = requestStatus.isGranted;
          _isCheckingPermission = false;
        });
      }
    }
  }

  @override
  void dispose() {
    _manualCodeController.dispose();
    unawaited(_scannerController.dispose().catchError((Object _) {}));
    super.dispose();
  }

  void _showValidationErrorDialog(
    String rawCode,
    String title,
    String message, {
    bool isNetworkError = false,
    bool isTimeout = false,
  }) {
    showDialog(
      context: context,
      barrierDismissible: false,
      builder: (ctx) => AlertDialog(
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(24)),
        title: Row(
          children: [
            Icon(
              isNetworkError || isTimeout
                  ? Icons.wifi_off_rounded
                  : Icons.error_outline_rounded,
              color: const Color(0xFFEF4444),
              size: 24,
            ),
            const SizedBox(width: 10),
            Expanded(
              child: Text(
                title,
                style:
                    const TextStyle(fontSize: 18, fontWeight: FontWeight.bold),
              ),
            ),
          ],
        ),
        content: Text(
          message,
          style: const TextStyle(
              fontSize: 14, color: Color(0xFF4B5563), height: 1.4),
        ),
        actions: [
          if (isNetworkError || isTimeout) ...[
            TextButton(
              onPressed: () {
                Navigator.pop(ctx);
                _resumeScanning();
              },
              child: const Text('Cancel',
                  style: TextStyle(color: Color(0xFF6B7280))),
            ),
            ElevatedButton(
              onPressed: () {
                Navigator.pop(ctx);
                _handleScannedCode(rawCode);
              },
              style: ElevatedButton.styleFrom(
                backgroundColor: const Color(0xFF00A36C),
                shape: RoundedRectangleBorder(
                    borderRadius: BorderRadius.circular(12)),
              ),
              child: const Text('Retry',
                  style: TextStyle(
                      color: Colors.white, fontWeight: FontWeight.bold)),
            ),
          ] else ...[
            TextButton(
              onPressed: () {
                Navigator.pop(ctx);
                _resumeScanning();
              },
              child: const Text('Try Again',
                  style: TextStyle(
                      color: Color(0xFF6B7280), fontWeight: FontWeight.bold)),
            ),
            ElevatedButton(
              onPressed: () {
                Navigator.pop(ctx);
                _resumeScanning();
                _showManualEntryDialog();
              },
              style: ElevatedButton.styleFrom(
                backgroundColor: const Color(0xFF00A36C),
                shape: RoundedRectangleBorder(
                    borderRadius: BorderRadius.circular(12)),
              ),
              child: const Text('Enter Code Manually',
                  style: TextStyle(
                      color: Colors.white, fontWeight: FontWeight.bold)),
            ),
          ],
        ],
      ),
    );
  }

  void _showDeviceConnectDialog(String deviceId) async {
    final user = FirebaseAuth.instance.currentUser;
    final input = await requestDispenserCode(context, deviceId: deviceId);
    if (!mounted) return;
    if (input == null) {
      _resumeScanning();
      return;
    }
    if (user == null) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(content: Text('Please sign in to link device.')),
      );
      _resumeScanning();
      return;
    }
    setState(() => _isProcessing = true);
    try {
      final patientUid = await _pairingService.devicePatientForUser(user.uid,
          patientUid: widget.patientUid);
      final patient = await FirebaseFirestore.instance
          .collection('users')
          .doc(patientUid)
          .get(const GetOptions(source: Source.server))
          .timeout(const Duration(seconds: 10));
      final patientName = widget.patientName ??
          (patient.data()?['name'] as String?) ??
          'Patient';
      await _pairingService.linkDeviceToPatient(
        deviceId: input.deviceId,
        pairingCode: input.pin,
        patientUid: patientUid,
        patientName: patientName,
      );
      if (mounted) {
        _resumeScanning();
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text(
                'SmartDose Dispenser ${input.deviceId} connected successfully!'),
            backgroundColor: const Color(0xFF00A36C),
          ),
        );
        Navigator.pop(context);
      }
    } catch (e) {
      if (mounted) {
        _resumeScanning();
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text(PairingService.describeDeviceConnectionError(e)),
            backgroundColor: const Color(0xFFEF4444),
          ),
        );
      }
    }
  }

  Future<void> _handleScannedCode(String rawCode) async {
    if (_isProcessing) return;
    _isScanningLocked = true;
    setState(() {
      _isProcessing = true;
    });

    try {
      try {
        await _scannerController.stop();
      } catch (_) {}

      final result =
          await _pairingService.validatePairingToken(rawCode).timeout(
                const Duration(seconds: 10),
                onTimeout: () => throw TimeoutException(
                    'Validation timed out. Please check network connection and try again.'),
              );
      if (!mounted) return;

      setState(() => _isProcessing = false);

      if (result['type'] == 'device') {
        _showDeviceConnectDialog(result['deviceId'] as String);
        return;
      }

      if (widget.patientUid?.isNotEmpty == true) {
        throw StateError(
            'Scan the dispenser QR here. The patient caregiver QR is used by a caregiver account.');
      }

      // Check if patient is already paired with another caregiver
      if (result['isAlreadyLinked'] == true) {
        showDialog(
          context: context,
          barrierDismissible: false,
          builder: (ctx) => AlertDialog(
            shape:
                RoundedRectangleBorder(borderRadius: BorderRadius.circular(24)),
            title: const Row(
              children: [
                Icon(Icons.info_outline_rounded,
                    color: Color(0xFF00A36C), size: 24),
                SizedBox(width: 8),
                Text('Pairing Connection'),
              ],
            ),
            content: Text(
              '${result['name'] ?? 'This patient'} is currently linked with ${result['existingCaregiverName'] ?? 'a caregiver'}. Pairing connects a patient and caregiver so they can access the appropriate medication information and features based on their roles.',
              style: const TextStyle(fontSize: 14, height: 1.45),
            ),
            actions: [
              TextButton(
                onPressed: () {
                  Navigator.pop(ctx);
                  _resumeScanning();
                },
                child: const Text('OK',
                    style: TextStyle(
                        color: Color(0xFF00A36C), fontWeight: FontWeight.bold)),
              ),
            ],
          ),
        ).then((_) {
          _resumeScanning();
        });
        return;
      }

      // Patient is eligible for pairing: show confirmation dialog directly
      showDialog(
        context: context,
        barrierDismissible: false,
        builder: (_) => ConfirmPairingDialog(patientData: result),
      ).then((_) {
        _resumeScanning();
      });
    } on TimeoutException {
      if (!mounted) return;
      setState(() => _isProcessing = false);
      _showValidationErrorDialog(
        rawCode,
        'Validation Timeout',
        'Validation timed out after 10 seconds. Please check your internet connection and try again.',
        isTimeout: true,
      );
    } catch (e) {
      if (!mounted) return;
      setState(() => _isProcessing = false);
      final errorMsg = e.toString().replaceAll('Exception: ', '');
      final isNetwork = errorMsg.toLowerCase().contains('network') ||
          errorMsg.toLowerCase().contains('connection') ||
          errorMsg.toLowerCase().contains('socket') ||
          errorMsg.toLowerCase().contains('offline');

      _showValidationErrorDialog(
        rawCode,
        isNetwork ? 'Connection Error' : 'Invalid QR Code',
        isNetwork
            ? 'Connection error. Please check your internet connection and try again.'
            : errorMsg,
        isNetworkError: isNetwork,
      );
    } finally {
      if (mounted && _isProcessing) {
        setState(() => _isProcessing = false);
      }
    }
  }

  void _showManualEntryDialog() {
    showDialog(
      context: context,
      builder: (ctx) {
        return AlertDialog(
          shape:
              RoundedRectangleBorder(borderRadius: BorderRadius.circular(24)),
          title: const Text('Enter Code Manually'),
          content: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              const Text(
                'Enter the patient\'s pairing code (e.g. SPD-8F4K-91XQ) or SmartDose hardware device ID (e.g. SD-0119).',
                style: TextStyle(fontSize: 13, color: Color(0xFF6B7280)),
              ),
              const SizedBox(height: 16),
              TextField(
                controller: _manualCodeController,
                textCapitalization: TextCapitalization.characters,
                inputFormatters: [
                  PairingCodeInputFormatter(),
                ],
                decoration: InputDecoration(
                  hintText: 'e.g. SPD-8F4K-91XQ',
                  border: OutlineInputBorder(
                      borderRadius: BorderRadius.circular(16)),
                  focusedBorder: OutlineInputBorder(
                    borderRadius: BorderRadius.circular(16),
                    borderSide:
                        const BorderSide(color: Color(0xFF00A36C), width: 2),
                  ),
                ),
              ),
            ],
          ),
          actions: [
            TextButton(
              onPressed: () => Navigator.pop(ctx),
              child: const Text('Cancel',
                  style: TextStyle(color: Color(0xFF6B7280))),
            ),
            ElevatedButton(
              onPressed: () {
                final code = _manualCodeController.text.trim();
                if (code.isNotEmpty) {
                  Navigator.pop(ctx);
                  _handleScannedCode(code);
                }
              },
              style: ElevatedButton.styleFrom(
                backgroundColor: const Color(0xFF00A36C),
                shape: RoundedRectangleBorder(
                    borderRadius: BorderRadius.circular(12)),
              ),
              child: const Text('Submit',
                  style: TextStyle(
                      color: Colors.white, fontWeight: FontWeight.bold)),
            ),
          ],
        );
      },
    );
  }

  @override
  Widget build(BuildContext context) {
    const emerald = Color(0xFF00A36C);

    if (_isCheckingExistingPairing) {
      return const Scaffold(
        backgroundColor: Colors.black,
        body: Center(child: SmartDoseLoading(size: 80)),
      );
    }

    // Caregiver Already Has an Active Patient -> Prevent 2nd active pairing
    if (_existingPairing != null) {
      return _buildAlreadyLinkedCaregiverState(emerald);
    }

    return Scaffold(
      backgroundColor: Colors.black,
      appBar: AppBar(
        backgroundColor: Colors.black,
        elevation: 0,
        leading: IconButton(
          icon:
              const Icon(Icons.arrow_back_ios_new_rounded, color: Colors.white),
          onPressed: () => Navigator.pop(context),
        ),
        title: Text(
          widget.patientUid?.trim().isNotEmpty == true
              ? 'Connect Dispenser'
              : 'Connect to Patient',
          style: const TextStyle(
              color: Colors.white, fontWeight: FontWeight.bold, fontSize: 18),
        ),
        actions: [
          // Torch Flashlight Toggle
          if (_hasCameraPermission)
            IconButton(
              icon: Icon(
                _isTorchOn ? Icons.flash_on_rounded : Icons.flash_off_rounded,
                color: _isTorchOn ? Colors.amber : Colors.white,
              ),
              onPressed: () async {
                await _scannerController.toggleTorch();
                setState(() => _isTorchOn = !_isTorchOn);
              },
              tooltip: 'Toggle Flashlight',
            ),
        ],
      ),
      body: _isCheckingPermission
          ? const Center(child: SmartDoseLoading(size: 80))
          : !_hasCameraPermission
              ? _buildPermissionDeniedState(emerald)
              : Stack(
                  children: [
                    // Mobile Scanner Camera Viewfinder
                    MobileScanner(
                      controller: _scannerController,
                      onDetect: (capture) async {
                        if (_isProcessing || _isScanningLocked) return;
                        for (final barcode in capture.barcodes) {
                          final raw = barcode.rawValue?.trim();
                          if (raw == null || raw.isEmpty) continue;

                          final now = DateTime.now();
                          if (_lastScannedValue == raw &&
                              _lastScannedTime != null &&
                              now.difference(_lastScannedTime!).inSeconds < 4) {
                            return;
                          }

                          _lastScannedValue = raw;
                          _lastScannedTime = now;
                          _isScanningLocked = true;
                          try {
                            await _scannerController.pause();
                          } catch (_) {}
                          _handleScannedCode(raw);
                          break;
                        }
                      },
                    ),

                    // Camera Viewfinder Frame Overlay (shifted slightly upward and horizontally centered)
                    Align(
                      alignment: const Alignment(0, -0.22),
                      child: Container(
                        width: 260,
                        height: 260,
                        decoration: BoxDecoration(
                          borderRadius: BorderRadius.circular(24),
                          border: Border.all(color: emerald, width: 3.5),
                          boxShadow: [
                            BoxShadow(
                              color: emerald.withValues(alpha: 0.25),
                              blurRadius: 18,
                            ),
                          ],
                        ),
                      ),
                    ),

                    // Instruction & Action Bottom Bar
                    Positioned(
                      bottom: 30,
                      left: 24,
                      right: 24,
                      child: Column(
                        children: [
                          Container(
                            padding: const EdgeInsets.symmetric(
                                horizontal: 16, vertical: 12),
                            decoration: BoxDecoration(
                              color: Colors.black.withValues(alpha: 0.75),
                              borderRadius: BorderRadius.circular(18),
                              border: Border.all(color: Colors.white12),
                            ),
                            child: const Text(
                              'Position the patient\'s QR code within the frame to scan',
                              textAlign: TextAlign.center,
                              style: TextStyle(
                                  color: Colors.white,
                                  fontSize: 13,
                                  height: 1.3),
                            ),
                          ),
                          const SizedBox(height: 14),
                          SizedBox(
                            width: double.infinity,
                            height: 50,
                            child: ElevatedButton.icon(
                              onPressed: _showManualEntryDialog,
                              icon: const Icon(Icons.keyboard_outlined,
                                  color: Colors.white, size: 20),
                              label: const Text(
                                'Enter Code Manually',
                                style: TextStyle(
                                    fontSize: 14,
                                    fontWeight: FontWeight.bold,
                                    color: Colors.white),
                              ),
                              style: ElevatedButton.styleFrom(
                                backgroundColor: emerald,
                                elevation: 0,
                                shape: RoundedRectangleBorder(
                                    borderRadius: BorderRadius.circular(16)),
                              ),
                            ),
                          ),
                        ],
                      ),
                    ),

                    if (_isProcessing)
                      Container(
                        color: Colors.black.withValues(alpha: 0.70),
                        child: Center(
                          child: Container(
                            margin: const EdgeInsets.symmetric(horizontal: 32),
                            padding: const EdgeInsets.all(24),
                            decoration: BoxDecoration(
                              color: const Color(0xFF1E1E22),
                              borderRadius: BorderRadius.circular(24),
                              border: Border.all(color: Colors.white12),
                              boxShadow: [
                                BoxShadow(
                                  color: Colors.black.withValues(alpha: 0.5),
                                  blurRadius: 20,
                                ),
                              ],
                            ),
                            child: Column(
                              mainAxisSize: MainAxisSize.min,
                              children: [
                                const SmartDoseLoading(
                                    size: 64, color: Colors.white),
                                const SizedBox(height: 18),
                                const Text(
                                  'Validating QR code...',
                                  style: TextStyle(
                                      color: Colors.white,
                                      fontWeight: FontWeight.bold,
                                      fontSize: 16),
                                ),
                                const SizedBox(height: 6),
                                const Text(
                                  'Verifying patient information and token security',
                                  textAlign: TextAlign.center,
                                  style: TextStyle(
                                      color: Colors.white60, fontSize: 12),
                                ),
                                const SizedBox(height: 20),
                                SizedBox(
                                  height: 40,
                                  child: OutlinedButton(
                                    onPressed: () {
                                      _resumeScanning();
                                    },
                                    style: OutlinedButton.styleFrom(
                                      side: const BorderSide(
                                          color: Colors.white30),
                                      shape: RoundedRectangleBorder(
                                          borderRadius:
                                              BorderRadius.circular(14)),
                                    ),
                                    child: const Text('Cancel',
                                        style: TextStyle(
                                            color: Colors.white70,
                                            fontSize: 13,
                                            fontWeight: FontWeight.bold)),
                                  ),
                                ),
                              ],
                            ),
                          ),
                        ),
                      ),
                  ],
                ),
    );
  }

  Widget _buildAlreadyLinkedCaregiverState(Color emerald) {
    final theme = Theme.of(context);
    final isDark = theme.brightness == Brightness.dark;
    final cardBgColor = theme.cardTheme.color ?? theme.colorScheme.surface;
    final primaryTextColor = theme.colorScheme.onSurface;
    final secondaryTextColor = primaryTextColor.withValues(alpha: 0.65);
    final patientName = _existingPairing?['patientName'] ?? 'your patient';

    return Scaffold(
      backgroundColor: theme.scaffoldBackgroundColor,
      appBar: AppBar(
        title: Text('Connect Patient',
            style: TextStyle(
                fontWeight: FontWeight.bold, color: primaryTextColor)),
        backgroundColor: cardBgColor,
        elevation: 0,
        leading: IconButton(
          icon: Icon(Icons.arrow_back_ios_new_rounded, color: primaryTextColor),
          onPressed: () => Navigator.pop(context),
        ),
      ),
      body: Center(
        child: SingleChildScrollView(
          padding: const EdgeInsets.all(28.0),
          child: Container(
            padding: const EdgeInsets.all(28),
            decoration: BoxDecoration(
              color: cardBgColor,
              borderRadius: BorderRadius.circular(28),
              boxShadow: [
                BoxShadow(
                  color: Colors.black.withValues(alpha: isDark ? 0.3 : 0.05),
                  blurRadius: 18,
                  offset: const Offset(0, 4),
                ),
              ],
            ),
            child: Column(
              mainAxisSize: MainAxisSize.min,
              children: [
                AppAvatar(
                  name: patientName,
                  size: 72,
                  showGradientBorder: true,
                ),
                const SizedBox(height: 20),
                Text(
                  'Patient Already Linked',
                  textAlign: TextAlign.center,
                  style: TextStyle(
                      fontSize: 22,
                      fontWeight: FontWeight.bold,
                      color: primaryTextColor),
                ),
                const SizedBox(height: 12),
                Text(
                  'You are actively paired with $patientName. Pairing connects a patient and caregiver so they can access the appropriate medication information and features based on their roles.\n\nTo connect with another patient, please manage your linked patient profile.',
                  textAlign: TextAlign.center,
                  style: TextStyle(
                      fontSize: 14, color: secondaryTextColor, height: 1.5),
                ),
                const SizedBox(height: 28),
                SizedBox(
                  width: double.infinity,
                  height: 50,
                  child: ElevatedButton.icon(
                    onPressed: () {
                      Navigator.pushReplacement(
                        context,
                        MaterialPageRoute(
                            builder: (_) =>
                                const LinkedAccountScreen(isCaregiver: true)),
                      );
                    },
                    icon: const Icon(LucideIcons.userRound,
                        color: Colors.white, size: 18),
                    label: const Text(
                      'Manage Linked Patient',
                      style: TextStyle(
                          fontSize: 15,
                          fontWeight: FontWeight.bold,
                          color: Colors.white),
                    ),
                    style: ElevatedButton.styleFrom(
                      backgroundColor: emerald,
                      elevation: 0,
                      shape: RoundedRectangleBorder(
                          borderRadius: BorderRadius.circular(16)),
                    ),
                  ),
                ),
                const SizedBox(height: 12),
                SizedBox(
                  width: double.infinity,
                  height: 50,
                  child: OutlinedButton(
                    onPressed: () => Navigator.pop(context),
                    style: OutlinedButton.styleFrom(
                      shape: RoundedRectangleBorder(
                          borderRadius: BorderRadius.circular(16)),
                    ),
                    child: const Text('Back to Home',
                        style: TextStyle(fontWeight: FontWeight.bold)),
                  ),
                ),
              ],
            ),
          ),
        ),
      ),
    );
  }

  Widget _buildPermissionDeniedState(Color emerald) {
    final theme = Theme.of(context);
    final isDark = theme.brightness == Brightness.dark;
    final cardBgColor = theme.cardTheme.color ?? theme.colorScheme.surface;
    final primaryTextColor = theme.colorScheme.onSurface;
    final secondaryTextColor = primaryTextColor.withValues(alpha: 0.65);

    return Center(
      child: SingleChildScrollView(
        padding: const EdgeInsets.all(28.0),
        child: Container(
          padding: const EdgeInsets.all(28),
          decoration: BoxDecoration(
            color: cardBgColor,
            borderRadius: BorderRadius.circular(28),
            boxShadow: [
              BoxShadow(
                color: Colors.black.withValues(alpha: isDark ? 0.4 : 0.08),
                blurRadius: 20,
              ),
            ],
          ),
          child: Column(
            mainAxisSize: MainAxisSize.min,
            children: [
              Container(
                width: 72,
                height: 72,
                decoration: BoxDecoration(
                  color: isDark
                      ? const Color(0xFF374151)
                      : const Color(0xFFFEF3C7),
                  shape: BoxShape.circle,
                ),
                child: const Icon(Icons.camera_alt_outlined,
                    color: Colors.amber, size: 36),
              ),
              const SizedBox(height: 20),
              Text(
                'Camera Permission Required',
                textAlign: TextAlign.center,
                style: TextStyle(
                    fontSize: 20,
                    fontWeight: FontWeight.bold,
                    color: primaryTextColor),
              ),
              const SizedBox(height: 10),
              Text(
                'To scan QR codes and connect to patients, SmartDose needs camera access.',
                textAlign: TextAlign.center,
                style: TextStyle(
                    fontSize: 14, color: secondaryTextColor, height: 1.4),
              ),
              const SizedBox(height: 24),
              SizedBox(
                width: double.infinity,
                height: 50,
                child: ElevatedButton.icon(
                  onPressed: () async {
                    final status = await Permission.camera.request();
                    if (status.isPermanentlyDenied) {
                      await openAppSettings();
                    }
                    _checkAndRequestCameraPermission();
                  },
                  icon: const Icon(Icons.security_rounded, color: Colors.white),
                  label: const Text(
                    'Grant Camera Permission',
                    style: TextStyle(
                        fontSize: 15,
                        fontWeight: FontWeight.bold,
                        color: Colors.white),
                  ),
                  style: ElevatedButton.styleFrom(
                    backgroundColor: emerald,
                    shape: RoundedRectangleBorder(
                        borderRadius: BorderRadius.circular(16)),
                  ),
                ),
              ),
            ],
          ),
        ),
      ),
    );
  }
}
