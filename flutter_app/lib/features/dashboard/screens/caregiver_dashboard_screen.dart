import 'dart:async';
import 'package:flutter/material.dart';
import 'package:flutter/services.dart';
import 'package:firebase_auth/firebase_auth.dart';
import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:smartdose/services/hardware_service.dart';
import 'package:smartdose/services/emergency_follow_up_service.dart';
import 'package:smartdose/shared/widgets/emergency_compartment_dialog.dart';
import 'package:smartdose/services/compartment_paths.dart';
import 'package:smartdose/services/dose_outcome.dart';
import 'package:smartdose/services/medication_schedule.dart';
import 'package:intl/intl.dart';
import 'package:lucide_icons_flutter/lucide_icons.dart';
import 'meds_tab.dart';
import 'history_tab.dart';
import 'alerts_tab.dart';
import 'profile_tab.dart';
import '../../pairing/services/pairing_service.dart';
import '../../pairing/screens/connect_patient_screen.dart';
import '../../pairing/screens/linked_account_screen.dart';
import '../../pairing/screens/emergency_contacts_screen.dart';
import 'package:smartdose/shared/widgets/app_avatar.dart';

// Firestore query snapshots are broadcast and do not replay their first value to
// dashboard sections that mount later. Keep one subscription and replay its
// latest result to every section, including errors and a bounded initial load.
class _RetainedDashboardStream<T> {
  final Set<MultiStreamController<T>> _listeners = {};
  late final StreamSubscription<T> _subscription;
  late final Timer _timer;
  T? _latest;
  Object? _error;
  bool _hasValue = false;
  bool _disposed = false;
  late final Stream<T> stream = Stream<T>.multi((sink) {
    if (_disposed) {
      sink.close();
      return;
    }
    _listeners.add(sink);
    if (_error != null) {
      sink.addError(_error!);
    } else if (_hasValue) {
      sink.add(_latest as T);
    }
    sink.onCancel = () => _listeners.remove(sink);
  });

  _RetainedDashboardStream(Stream<T> source, Duration timeout) {
    _timer =
        Timer(timeout, () => _fail(TimeoutException('Data load timed out.')));
    _subscription = source.listen(
        (value) {
          if (_disposed) return;
          _timer.cancel();
          _latest = value;
          _hasValue = true;
          _error = null;
          for (final sink in _listeners.toList()) {
            sink.add(value);
          }
        },
        onError: (Object error) => _fail(error),
        onDone: () {
          if (!_disposed) _fail(StateError('Data connection closed.'));
        });
  }

  void _fail(Object error) {
    if (_disposed) return;
    _timer.cancel();
    _error = error;
    _hasValue = false;
    for (final sink in _listeners.toList()) {
      sink.addError(error);
    }
  }

  void dispose() {
    _disposed = true;
    _timer.cancel();
    unawaited(_subscription.cancel());
    for (final sink in _listeners.toList()) {
      sink.close();
    }
    _listeners.clear();
  }
}

class CaregiverHomeScreen extends StatefulWidget {
  final String userName;
  final VoidCallback onSignOut;

  const CaregiverHomeScreen({
    super.key,
    this.userName = 'Caregiver',
    required this.onSignOut,
  });

  @override
  State<CaregiverHomeScreen> createState() => _CaregiverHomeScreenState();
}

class _CaregiverHomeScreenState extends State<CaregiverHomeScreen> {
  int _currentIndex = 0;
  int _unreadAlertsCount = 0;
  Map<String, dynamic>? _userFirestoreData;
  StreamSubscription? _userSub;
  StreamSubscription? _unreadSub;
  StreamSubscription? _patientSub;
  Timer? _patientLoadTimer;
  String? _patientConnectionError;

  Map<String, dynamic>? _linkedPatient;
  String? _linkedPatientUid;

  DateTime? _lastBackPressTime;

  @override
  void initState() {
    super.initState();
    _listenToRealtimeUserData();
    _listenToUnreadNotifications();
    _listenToLinkedPatient();
  }

  @override
  void dispose() {
    _userSub?.cancel();
    _unreadSub?.cancel();
    _patientSub?.cancel();
    _patientLoadTimer?.cancel();
    super.dispose();
  }

  void _listenToLinkedPatient() {
    final user = FirebaseAuth.instance.currentUser;
    if (user == null) return;
    _patientSub?.cancel();
    _patientLoadTimer?.cancel();
    _patientConnectionError = null;
    void fail() {
      if (!mounted) return;
      _patientLoadTimer?.cancel();
      setState(() {
        _linkedPatient = null;
        _linkedPatientUid = null;
        _patientConnectionError = 'Could not load your patient connection.';
      });
    }

    _patientLoadTimer = Timer(const Duration(seconds: 12), fail);

    _patientSub = PairingService().getConnectedPatientsStream(user.uid).listen(
        (patients) {
      if (!mounted) return;
      _patientLoadTimer?.cancel();
      setState(() {
        _patientConnectionError = null;
        if (patients.isNotEmpty) {
          _linkedPatient = patients.first;
          _linkedPatientUid = patients.first['patientUid'] as String?;
        } else {
          _linkedPatient = null;
          _linkedPatientUid = null;
        }
      });
    }, onError: (Object error) => fail());
  }

  void _listenToRealtimeUserData() {
    final user = FirebaseAuth.instance.currentUser;
    if (user == null) return;
    _userSub = FirebaseFirestore.instance
        .collection('users')
        .doc(user.uid)
        .snapshots()
        .listen((doc) {
      if (doc.exists && doc.data() != null && mounted) {
        setState(() => _userFirestoreData = doc.data());
      }
    }, onError: (Object error) {
      if (mounted) setState(() => _userFirestoreData = null);
    });
  }

  void _listenToUnreadNotifications() {
    final user = FirebaseAuth.instance.currentUser;
    if (user == null) return;
    _unreadSub = FirebaseFirestore.instance
        .collection('notifications')
        .doc(user.uid)
        .collection('items')
        .where('isRead', isEqualTo: false)
        .snapshots()
        .listen((snapshot) {
      if (mounted) {
        setState(() => _unreadAlertsCount = snapshot.docs.length);
      }
    }, onError: (Object error) {
      if (mounted) setState(() => _unreadAlertsCount = 0);
    });
  }

  String get _displayName {
    if (_userFirestoreData != null &&
        _userFirestoreData!['name'] != null &&
        (_userFirestoreData!['name'] as String).trim().isNotEmpty) {
      return _userFirestoreData!['name'];
    }
    return widget.userName;
  }

  String get _userInitials {
    final name = _displayName.trim();
    final parts =
        name.split(RegExp(r'\s+')).where((p) => p.isNotEmpty).toList();
    if (parts.length >= 2) return '${parts[0][0]}${parts[1][0]}'.toUpperCase();
    if (parts.isNotEmpty && parts[0].isNotEmpty) {
      return parts[0][0].toUpperCase();
    }
    return 'CG';
  }

  String _patientTabSection = 'schedule';

  void _switchTab(int index, {String section = 'schedule'}) {
    setState(() {
      _currentIndex = index;
      if (index == 1) {
        _patientTabSection = section;
      }
    });
  }

  Future<void> _markAllNotificationsRead() async {
    final user = FirebaseAuth.instance.currentUser;
    if (user == null) {
      setState(() => _unreadAlertsCount = 0);
      return;
    }
    final batch = FirebaseFirestore.instance.batch();
    final unreadDocs = await FirebaseFirestore.instance
        .collection('notifications')
        .doc(user.uid)
        .collection('items')
        .where('isRead', isEqualTo: false)
        .get();
    for (var doc in unreadDocs.docs) {
      batch.update(doc.reference, {'isRead': true});
    }
    await batch.commit();
    if (mounted) {
      setState(() => _unreadAlertsCount = 0);
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
          content: Text('All notifications marked as read.'),
          backgroundColor: Color(0xFF00A36C),
          duration: Duration(seconds: 2),
        ),
      );
    }
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final isDark = theme.brightness == Brightness.dark;

    return PopScope(
      canPop: false,
      onPopInvokedWithResult: (didPop, result) {
        if (didPop) return;
        if (Navigator.of(context).canPop()) {
          Navigator.of(context).pop();
          return;
        }
        if (_currentIndex != 0) {
          setState(() => _currentIndex = 0);
        } else {
          final now = DateTime.now();
          if (_lastBackPressTime == null ||
              now.difference(_lastBackPressTime!) >
                  const Duration(seconds: 2)) {
            _lastBackPressTime = now;
            ScaffoldMessenger.of(context).showSnackBar(
              SnackBar(
                content: const Row(
                  children: [
                    Icon(Icons.touch_app_rounded,
                        color: Colors.white, size: 18),
                    SizedBox(width: 8),
                    Text('Press back again to exit'),
                  ],
                ),
                backgroundColor: const Color(0xFF374151),
                duration: const Duration(seconds: 2),
                behavior: SnackBarBehavior.floating,
                margin: const EdgeInsets.only(bottom: 80, left: 40, right: 40),
                shape: RoundedRectangleBorder(
                    borderRadius: BorderRadius.circular(20)),
              ),
            );
          } else {
            SystemNavigator.pop();
          }
        }
      },
      child: Scaffold(
        backgroundColor: theme.scaffoldBackgroundColor,
        body: SafeArea(
          child: IndexedStack(
            index: _currentIndex,
            children: [
              // Tab 0: Dedicated Caregiver Home
              CaregiverHomeTab(
                caregiverName: _displayName,
                caregiverInitials: _userInitials,
                linkedPatient: _linkedPatient,
                patientUid: _linkedPatientUid,
                connectionError: _patientConnectionError,
                onRetryConnection: () => setState(_listenToLinkedPatient),
                unreadCount: _unreadAlertsCount,
                onGoToPatient: () => _switchTab(1, section: 'schedule'),
                onGoToInventory: () => _switchTab(1, section: 'inventory'),
                onGoToHistory: () => _switchTab(2),
                onGoToProfile: () => _switchTab(3),
                onGoToAlerts: () => Navigator.push(
                  context,
                  MaterialPageRoute(
                    builder: (_) => PatientAlertsTab(
                      onMarkAllRead: _markAllNotificationsRead,
                    ),
                  ),
                ),
              ),

              // Tab 1: Patient Screen (Schedules & Inventory for linked patient)
              _linkedPatientUid != null
                  ? PatientMedsTab(
                      key: ValueKey('$_linkedPatientUid-$_patientTabSection'),
                      isCaregiver: true,
                      patientUid: _linkedPatientUid,
                      initialSection: _patientTabSection,
                    )
                  : _buildNoPatientView(theme, isDark),

              // Tab 2: History (Adherence and dose logs for linked patient)
              _linkedPatientUid != null
                  ? PatientHistoryTab(
                      patientUid: _linkedPatientUid,
                    )
                  : _buildNoPatientView(theme, isDark),

              // Tab 3: Caregiver Profile
              PatientProfileTab(
                fallbackName: _displayName,
                onSignOut: widget.onSignOut,
                patientUid: _linkedPatientUid,
                onNavigateToInventory: () =>
                    _switchTab(1, section: 'inventory'),
              ),
            ],
          ),
        ),

        // Caregiver Bottom Navigation (Home, Patient, History, Profile)
        bottomNavigationBar: Container(
          padding: const EdgeInsets.symmetric(vertical: 8, horizontal: 12),
          decoration: BoxDecoration(
            color: theme.colorScheme.surface,
            boxShadow: [
              BoxShadow(
                color: Colors.black.withValues(alpha: isDark ? 0.25 : 0.05),
                blurRadius: 16,
                offset: const Offset(0, -4),
              ),
            ],
          ),
          child: Row(
            mainAxisAlignment: MainAxisAlignment.spaceAround,
            children: [
              _buildNavItem(0, LucideIcons.home, 'Home'),
              _buildNavItem(1, LucideIcons.heartPulse, 'Patient'),
              _buildNavItem(2, LucideIcons.libraryBig, 'History'),
              _buildNavItem(3, LucideIcons.userRound, 'Profile'),
            ],
          ),
        ),
      ),
    );
  }

  Widget _buildNavItem(int index, IconData icon, String label) {
    final isSelected = _currentIndex == index;
    final theme = Theme.of(context);
    const primaryColor = Color(0xFF00A36C);
    final unselectedColor = theme.colorScheme.onSurface.withValues(alpha: 0.5);

    return InkWell(
      onTap: () => _switchTab(index),
      borderRadius: BorderRadius.circular(16),
      child: Padding(
        padding: const EdgeInsets.symmetric(horizontal: 14, vertical: 6),
        child: Column(
          mainAxisSize: MainAxisSize.min,
          children: [
            AnimatedScale(
              scale: isSelected ? 1.15 : 1.0,
              duration: const Duration(milliseconds: 200),
              child: Icon(
                icon,
                color: isSelected ? primaryColor : unselectedColor,
                size: 24,
              ),
            ),
            const SizedBox(height: 4),
            Text(
              label,
              style: TextStyle(
                fontSize: 11,
                fontWeight: isSelected ? FontWeight.bold : FontWeight.w500,
                color: isSelected ? primaryColor : unselectedColor,
              ),
            ),
          ],
        ),
      ),
    );
  }

  Widget _buildNoPatientView(ThemeData theme, bool isDark) {
    const emerald = Color(0xFF00A36C);
    final primaryTextColor = theme.colorScheme.onSurface;
    final secondaryTextColor = primaryTextColor.withValues(alpha: 0.65);

    return Center(
      child: Padding(
        padding: const EdgeInsets.all(32.0),
        child: Column(
          mainAxisAlignment: MainAxisAlignment.center,
          children: [
            Container(
              width: 80,
              height: 80,
              decoration: BoxDecoration(
                color:
                    isDark ? const Color(0xFF1E2D25) : const Color(0xFFE8F8F0),
                shape: BoxShape.circle,
              ),
              child: const Icon(LucideIcons.userX, color: emerald, size: 38),
            ),
            const SizedBox(height: 20),
            Text(
              'No Linked Patient',
              style: TextStyle(
                  fontSize: 22,
                  fontWeight: FontWeight.bold,
                  color: primaryTextColor),
            ),
            const SizedBox(height: 10),
            Text(
              'Connect with your patient by scanning their QR code to access their medication schedule, dispenser status, and activity logs.',
              textAlign: TextAlign.center,
              style: TextStyle(
                  fontSize: 14, color: secondaryTextColor, height: 1.45),
            ),
            const SizedBox(height: 28),
            ElevatedButton.icon(
              onPressed: () {
                Navigator.push(
                  context,
                  MaterialPageRoute(
                      builder: (_) => const ConnectPatientScreen()),
                );
              },
              icon: const Icon(LucideIcons.scanLine,
                  color: Colors.white, size: 18),
              label: const Text('Connect to Patient',
                  style: TextStyle(
                      fontWeight: FontWeight.bold, color: Colors.white)),
              style: ElevatedButton.styleFrom(
                backgroundColor: emerald,
                padding:
                    const EdgeInsets.symmetric(horizontal: 24, vertical: 14),
                shape: RoundedRectangleBorder(
                    borderRadius: BorderRadius.circular(20)),
              ),
            ),
          ],
        ),
      ),
    );
  }
}

// ─────────────────────────────────────────────────────────────────────────────
// Dedicated Caregiver Home Tab
// ─────────────────────────────────────────────────────────────────────────────

class CaregiverHomeTab extends StatefulWidget {
  final String caregiverName;
  final String caregiverInitials;
  final Map<String, dynamic>? linkedPatient;
  final String? patientUid;
  final int unreadCount;
  final VoidCallback onGoToPatient;
  final VoidCallback onGoToInventory;
  final VoidCallback onGoToHistory;
  final VoidCallback onGoToProfile;
  final VoidCallback onGoToAlerts;
  final FirebaseFirestore? firestore;
  final Duration loadTimeout;
  final DateTime Function()? clock;
  final String? connectionError;
  final VoidCallback? onRetryConnection;

  const CaregiverHomeTab({
    super.key,
    required this.caregiverName,
    required this.caregiverInitials,
    required this.linkedPatient,
    required this.patientUid,
    required this.unreadCount,
    required this.onGoToPatient,
    required this.onGoToInventory,
    required this.onGoToHistory,
    required this.onGoToProfile,
    required this.onGoToAlerts,
    this.firestore,
    this.loadTimeout = const Duration(seconds: 12),
    this.clock,
    this.connectionError,
    this.onRetryConnection,
  });

  @override
  State<CaregiverHomeTab> createState() => _CaregiverHomeTabState();
}

class _CaregiverHomeTabState extends State<CaregiverHomeTab> {
  Stream<QuerySnapshot<Map<String, dynamic>>>? _schedulesStream;
  Stream<QuerySnapshot<Map<String, dynamic>>>? _todayLogsStream;
  Stream<QuerySnapshot<Map<String, dynamic>>>? _compartmentsStream;
  Stream<DocumentSnapshot<Map<String, dynamic>>>? _patientUserDocStream;

  String? _deviceId;
  StreamSubscription? _userSub;
  final List<_RetainedDashboardStream<dynamic>> _liveValues = [];
  final List<_RetainedDashboardStream<dynamic>> _deviceValues = [];
  int _scopeGeneration = 0;
  bool _dispatchingEmergency = false;

  FirebaseFirestore get _db => widget.firestore ?? FirebaseFirestore.instance;
  DateTime get _now => widget.clock?.call() ?? DateTime.now();

  bool _isKnownEventOnDay(Map<String, dynamic> data, DateTime day) {
    if (data['eventTimeKnown'] == false) return false;
    final timestamp = data['timestamp'];
    if (timestamp is! Timestamp) return false;
    final start = DateTime(day.year, day.month, day.day);
    final event = timestamp.toDate();
    return !event.isBefore(start) &&
        event.isBefore(start.add(const Duration(days: 1)));
  }

  Stream<T> _retain<T>(Stream<T> source, {bool deviceScoped = false}) {
    final value = _RetainedDashboardStream<T>(source, widget.loadTimeout);
    (deviceScoped ? _deviceValues : _liveValues).add(value);
    return value.stream;
  }

  Widget _dataState(AsyncSnapshot<dynamic> snapshot, String label) {
    return Padding(
      padding: const EdgeInsets.symmetric(vertical: 16),
      child: snapshot.hasError
          ? Column(children: [
              Text(
                  'Could not load $label. Check your connection and patient access.'),
              TextButton(
                  onPressed: () => setState(_initStreams),
                  child: const Text('Retry')),
            ])
          : const Center(child: CircularProgressIndicator()),
    );
  }

  List<QueryDocumentSnapshot<Map<String, dynamic>>> _currentCompartments(
      QuerySnapshot<Map<String, dynamic>>? snapshot) {
    final bySlot = <int, QueryDocumentSnapshot<Map<String, dynamic>>>{};
    for (final doc
        in snapshot?.docs ?? <QueryDocumentSnapshot<Map<String, dynamic>>>[]) {
      final data = doc.data();
      if (data['patientUid'] != widget.patientUid ||
          data['deviceId'] != _deviceId) {
        continue;
      }
      final slot = (data['compartmentNumber'] as num?)?.toInt();
      if (slot == null || slot < 1 || slot > 10) continue;
      if (!bySlot.containsKey(slot) ||
          doc.id == compartmentDocumentId(_deviceId!, slot)) {
        bySlot[slot] = doc;
      }
    }
    return bySlot.values.toList();
  }

  List<QueryDocumentSnapshot<Map<String, dynamic>>> _todaySchedules(
      QuerySnapshot<Map<String, dynamic>>? snapshot) {
    final docs =
        (snapshot?.docs ?? <QueryDocumentSnapshot<Map<String, dynamic>>>[])
            .where((doc) =>
                doc.data()['patientUid'] == widget.patientUid &&
                doc.data()['deviceId'] == _deviceId &&
                scheduledDoseForDay(doc.data(), _now) != null)
            .toList();
    docs.sort((a, b) => scheduledDoseForDay(a.data(), _now)!
        .compareTo(scheduledDoseForDay(b.data(), _now)!));
    return docs;
  }

  Future<void> _onCaregiverEmergencyDispense() async {
    final uid = widget.patientUid;
    if (uid == null || _dispatchingEmergency) return;
    final patientName = widget.linkedPatient?['patientName'] ?? 'your patient';

    final deviceId = _deviceId;
    if (deviceId == null || deviceId.isEmpty) {
      ScaffoldMessenger.of(context).showSnackBar(
        const SnackBar(
            content: Text('Connect the patient?s SmartDose dispenser first.')),
      );
      return;
    }
    final selection = await showEmergencyCompartmentDialog(context,
        firestore: _db,
        patientUid: uid,
        deviceId: deviceId,
        timeout: widget.loadTimeout);
    if (selection == null ||
        !mounted ||
        _dispatchingEmergency ||
        widget.patientUid != uid ||
        _deviceId != deviceId) {
      return;
    }
    final caregiverUid = FirebaseAuth.instance.currentUser?.uid;
    final caregiverName = widget.caregiverName;
    setState(() => _dispatchingEmergency = true);
    String? requestId;
    final followUp = EmergencyFollowUpService(
      firestore: _db,
      timeout: widget.loadTimeout,
      onError: (_) {
        if (mounted && widget.patientUid == uid && _deviceId == deviceId) {
          ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
            content: Text(
                'Some dispenser history or alert updates could not be saved. Check your connection.'),
          ));
        }
      },
    );
    try {
      await verifyEmergencyCompartment(
          firestore: _db,
          patientUid: uid,
          deviceId: deviceId,
          selection: selection,
          timeout: widget.loadTimeout);
      if (!mounted || widget.patientUid != uid || _deviceId != deviceId) return;
      final result = await HardwareService.instance.sendCommand(
        deviceId: deviceId,
        expectedPatientUid: uid,
        type: 'emergency',
        slot: selection.slot,
        quantity: 1,
        beforeSend: (commandId) async {
          requestId = commandId;
          await _db.collection('emergencyRequests').doc(commandId).set({
            'commandId': commandId,
            'patientId': uid,
            'patientUid': uid,
            'deviceId': deviceId,
            'slot': selection.slot,
            'medicationName': selection.medicationName,
            'dosage': selection.dosage,
            'initiatedBy': 'caregiver',
            'caregiverUid': caregiverUid,
            'caregiverName': caregiverName,
            'status': 'requested',
            'requestedAt': FieldValue.serverTimestamp(),
          }).timeout(widget.loadTimeout);
        },
      );
      followUp.confirmed(
        commandId: result.id,
        patientUid: uid,
        patientName: patientName,
        deviceId: deviceId,
        caregiverName: caregiverName,
      );
      if (mounted && widget.patientUid == uid) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(
            content: Text('ESP32 confirmed the emergency dose dispense.'),
            backgroundColor: Color(0xFF00A36C),
          ),
        );
      }
    } catch (error) {
      if (requestId != null) {
        final unknown =
            error is HardwareCommandException && error.outcomeUnknown;
        followUp.recordOutcome(requestId!, unknown ? 'unknown' : 'failed');
      }
      if (mounted && widget.patientUid == uid) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text('Emergency dispense: $error'),
            backgroundColor: const Color(0xFFEF4444),
          ),
        );
      }
    } finally {
      if (mounted) setState(() => _dispatchingEmergency = false);
    }
  }

  @override
  void initState() {
    super.initState();
    _initStreams();
  }

  @override
  void didUpdateWidget(CaregiverHomeTab oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.patientUid != widget.patientUid) {
      _initStreams();
    }
  }

  @override
  void dispose() {
    _scopeGeneration++;
    _userSub?.cancel();
    for (final value in _liveValues) {
      value.dispose();
    }
    for (final value in _deviceValues) {
      value.dispose();
    }
    super.dispose();
  }

  void _initStreams() {
    final generation = ++_scopeGeneration;
    _userSub?.cancel();
    for (final value in _liveValues) {
      value.dispose();
    }
    _liveValues.clear();
    for (final value in _deviceValues) {
      value.dispose();
    }
    _deviceValues.clear();
    _deviceId = null;
    _schedulesStream = null;
    _todayLogsStream = null;
    _compartmentsStream = null;
    final uid = widget.patientUid;
    if (uid == null || uid.isEmpty) {
      _schedulesStream = null;
      _todayLogsStream = null;
      _compartmentsStream = null;
      _patientUserDocStream = null;
      return;
    }

    _patientUserDocStream =
        _retain(_db.collection('users').doc(uid).snapshots());

    _userSub?.cancel();
    _userSub = _patientUserDocStream?.listen((doc) {
      if (!mounted ||
          widget.patientUid != uid ||
          generation != _scopeGeneration) {
        return;
      }
      final deviceId = doc.data()?['deviceId'] as String?;
      final resolved =
          deviceId?.trim().isNotEmpty == true ? deviceId!.trim() : null;
      if (resolved == _deviceId) return;
      setState(() {
        for (final value in _deviceValues) {
          value.dispose();
        }
        _deviceValues.clear();
        _deviceId = resolved;
        _schedulesStream = resolved == null
            ? null
            : _retain(
                _db
                    .collection('schedules')
                    .where('patientUid', isEqualTo: uid)
                    .where('deviceId', isEqualTo: resolved)
                    .snapshots(),
                deviceScoped: true);
        _todayLogsStream = resolved == null
            ? null
            : _retain(
                _db
                    .collection('dispensingLogs')
                    .where('patientUid', isEqualTo: uid)
                    .where('deviceId', isEqualTo: resolved)
                    .snapshots(),
                deviceScoped: true);
        _compartmentsStream = resolved == null
            ? null
            : _retain(
                _db
                    .collection('compartments')
                    .where('patientUid', isEqualTo: uid)
                    .where('deviceId', isEqualTo: resolved)
                    .snapshots(),
                deviceScoped: true);
      });
    }, onError: (Object error) {
      if (mounted &&
          widget.patientUid == uid &&
          generation == _scopeGeneration) {
        setState(() {
          _deviceId = null;
          _schedulesStream = null;
          _todayLogsStream = null;
          _compartmentsStream = null;
          for (final value in _deviceValues) {
            value.dispose();
          }
          _deviceValues.clear();
        });
      }
    });
  }

  String get _greeting {
    final hour = DateTime.now().hour;
    if (hour < 12) return 'Good morning';
    if (hour < 17) return 'Good afternoon';
    return 'Good evening';
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final isDark = theme.brightness == Brightness.dark;
    final primaryTextColor = theme.colorScheme.onSurface;
    final secondaryTextColor = primaryTextColor.withValues(alpha: 0.65);
    const emerald = Color(0xFF00A36C);

    return SingleChildScrollView(
      physics: const BouncingScrollPhysics(),
      padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 16),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          // ── Caregiver Header ──────────────────────────────────────────────
          _buildCaregiverHeader(
              theme, isDark, primaryTextColor, secondaryTextColor, emerald),
          const SizedBox(height: 20),

          if (widget.connectionError != null) ...[
            Text(widget.connectionError!),
            TextButton(
                onPressed: widget.onRetryConnection,
                child: const Text('Retry connection')),
          ],

          // If no linked patient -> Empty state card with action
          if (widget.patientUid == null) ...[
            _buildEmptyPatientCard(
                theme, isDark, primaryTextColor, secondaryTextColor, emerald),
            const SizedBox(height: 24),
            _buildCaregiverGuidanceCard(
                theme, isDark, primaryTextColor, secondaryTextColor, emerald),
          ] else ...[
            // ── Linked Patient Overview Card ─────────────────────────────────
            _buildLinkedPatientCard(
                theme, isDark, primaryTextColor, secondaryTextColor, emerald),
            const SizedBox(height: 20),

            if (_deviceId == null)
              const Text(
                  'Connect your patient\'s dispenser to view current medication and inventory.')
            else ...[
              // ── Actionable Alerts & Attention Banner ─────────────────────────
              _buildActionableAlertsBanner(
                  theme, isDark, primaryTextColor, secondaryTextColor, emerald),
              const SizedBox(height: 20),

              // ── Medication Monitoring & Adherence ────────────────────────────
              _buildMedicationMonitoringSection(
                  theme, isDark, primaryTextColor, secondaryTextColor, emerald),
              const SizedBox(height: 24),

              // ── Dispenser Pill Inventory Overview ────────────────────────────
              _buildInventoryOverviewSection(
                  theme, isDark, primaryTextColor, secondaryTextColor, emerald),
              const SizedBox(height: 24),

              // ── Caregiver Quick Actions ──────────────────────────────────────
              _buildCaregiverQuickActions(
                  theme, isDark, primaryTextColor, emerald),
              const SizedBox(height: 24),

              // ── Patient Recent Medication Activity ───────────────────────────
              _buildRecentActivitySection(
                  theme, isDark, primaryTextColor, secondaryTextColor, emerald),
              const SizedBox(height: 16),
            ],
          ],
        ],
      ),
    );
  }

  Widget _buildCaregiverHeader(
    ThemeData theme,
    bool isDark,
    Color primaryTextColor,
    Color secondaryTextColor,
    Color emerald,
  ) {
    return Row(
      mainAxisAlignment: MainAxisAlignment.spaceBetween,
      children: [
        Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              children: [
                Text(
                  _greeting,
                  style: TextStyle(
                    fontSize: 14,
                    color: secondaryTextColor,
                    fontWeight: FontWeight.w500,
                  ),
                ),
                const SizedBox(width: 8),
                // Clear but subtle Role Indicator Badge
                Container(
                  padding:
                      const EdgeInsets.symmetric(horizontal: 8, vertical: 2),
                  decoration: BoxDecoration(
                    color: isDark
                        ? const Color(0xFF1E2D25)
                        : const Color(0xFFE8F8F0),
                    borderRadius: BorderRadius.circular(10),
                    border: Border.all(color: emerald.withValues(alpha: 0.3)),
                  ),
                  child: Text(
                    'Caregiver',
                    style: TextStyle(
                      fontSize: 11,
                      fontWeight: FontWeight.bold,
                      color: emerald,
                    ),
                  ),
                ),
              ],
            ),
            const SizedBox(height: 4),
            Text(
              widget.caregiverName,
              style: TextStyle(
                fontSize: 24,
                fontWeight: FontWeight.w800,
                color: primaryTextColor,
                letterSpacing: -0.5,
              ),
            ),
          ],
        ),

        // Notification Bell & Profile Avatar
        Row(
          children: [
            GestureDetector(
              onTap: widget.onGoToAlerts,
              child: Container(
                width: 44,
                height: 44,
                decoration: BoxDecoration(
                  color: theme.cardTheme.color ?? theme.colorScheme.surface,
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
                    if (widget.unreadCount > 0)
                      Positioned(
                        top: 10,
                        right: 10,
                        child: Container(
                          width: 8,
                          height: 8,
                          decoration: const BoxDecoration(
                            color: Color(0xFFEF4444),
                            shape: BoxShape.circle,
                          ),
                        ),
                      ),
                  ],
                ),
              ),
            ),
            const SizedBox(width: 12),
            GestureDetector(
              onTap: widget.onGoToProfile,
              child: AppAvatar(
                name: widget.caregiverName,
                size: 44,
                showGradientBorder: true,
              ),
            ),
          ],
        ),
      ],
    );
  }

  Widget _buildEmptyPatientCard(
    ThemeData theme,
    bool isDark,
    Color primaryTextColor,
    Color secondaryTextColor,
    Color emerald,
  ) {
    return Container(
      width: double.infinity,
      padding: const EdgeInsets.all(26),
      decoration: BoxDecoration(
        color: emerald,
        borderRadius: BorderRadius.circular(28),
        boxShadow: [
          BoxShadow(
            color: emerald.withValues(alpha: 0.32),
            blurRadius: 18,
            offset: const Offset(0, 6),
          ),
        ],
      ),
      child: Column(
        children: [
          Container(
            width: 68,
            height: 68,
            decoration: BoxDecoration(
              color: Colors.white.withValues(alpha: 0.2),
              shape: BoxShape.circle,
            ),
            child:
                const Icon(LucideIcons.scanLine, color: Colors.white, size: 32),
          ),
          const SizedBox(height: 14),
          Container(
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 4),
            decoration: BoxDecoration(
              color: Colors.white.withValues(alpha: 0.2),
              borderRadius: BorderRadius.circular(16),
            ),
            child: const Text(
              'Not Connected',
              style: TextStyle(
                  fontSize: 12,
                  fontWeight: FontWeight.bold,
                  color: Colors.white),
            ),
          ),
          const SizedBox(height: 10),
          const Text(
            'No Patient Linked Yet',
            style: TextStyle(
                fontSize: 20, fontWeight: FontWeight.bold, color: Colors.white),
          ),
          const SizedBox(height: 8),
          const Text(
            'Pair your caregiver account with your patient by scanning their account QR code. Once paired, you can view their medication adherence and dispenser connectivity.',
            textAlign: TextAlign.center,
            style: TextStyle(fontSize: 13, color: Colors.white70, height: 1.45),
          ),
          const SizedBox(height: 22),
          SizedBox(
            width: double.infinity,
            height: 50,
            child: ElevatedButton.icon(
              onPressed: () {
                Navigator.push(
                  context,
                  MaterialPageRoute(
                      builder: (_) => const ConnectPatientScreen()),
                );
              },
              icon: const Icon(LucideIcons.scanLine,
                  color: Color(0xFF00A36C), size: 18),
              label: const Text(
                'Scan a Patient',
                style: TextStyle(
                    fontSize: 15,
                    fontWeight: FontWeight.bold,
                    color: Color(0xFF00A36C)),
              ),
              style: ElevatedButton.styleFrom(
                backgroundColor: Colors.white,
                foregroundColor: emerald,
                elevation: 0,
                shape: RoundedRectangleBorder(
                    borderRadius: BorderRadius.circular(26)),
              ),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildCaregiverGuidanceCard(
    ThemeData theme,
    bool isDark,
    Color primaryTextColor,
    Color secondaryTextColor,
    Color emerald,
  ) {
    return Container(
      padding: const EdgeInsets.all(18),
      decoration: BoxDecoration(
        color: isDark ? const Color(0xFF1E2D25) : const Color(0xFFE8F8F0),
        borderRadius: BorderRadius.circular(22),
        border: Border.all(color: emerald.withValues(alpha: 0.25)),
      ),
      child: Row(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Icon(LucideIcons.info, color: emerald, size: 20),
          const SizedBox(width: 12),
          Expanded(
            child: Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Text(
                  'Caregiver & Patient Pairing',
                  style: TextStyle(
                    fontSize: 13,
                    fontWeight: FontWeight.bold,
                    color: isDark ? Colors.white : const Color(0xFF065F46),
                  ),
                ),
                const SizedBox(height: 4),
                Text(
                  'Pairing connects a patient and caregiver so they can access the appropriate medication information and features based on their roles.',
                  style: TextStyle(
                    fontSize: 12,
                    color: isDark
                        ? const Color(0xFFA7F3D0)
                        : const Color(0xFF047857),
                    height: 1.35,
                  ),
                ),
              ],
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildLinkedPatientCard(
    ThemeData theme,
    bool isDark,
    Color primaryTextColor,
    Color secondaryTextColor,
    Color emerald,
  ) {
    return StreamBuilder<DocumentSnapshot<Map<String, dynamic>>>(
      stream: _patientUserDocStream,
      builder: (context, userSnap) {
        if (userSnap.hasError || !userSnap.hasData) {
          return _dataState(userSnap, 'patient details');
        }
        final userData = userSnap.data?.data();
        final patientName = userData?['displayName'] ??
            userData?['name'] ??
            widget.linkedPatient?['patientName'] ??
            'Linked Patient';
        final patientEmail =
            userData?['email'] ?? widget.linkedPatient?['patientEmail'] ?? '';
        final photoUrl = userData?['photoUrl'] as String? ??
            widget.linkedPatient?['photoUrl'] as String?;

        return StreamBuilder<QuerySnapshot<Map<String, dynamic>>>(
          stream: _schedulesStream,
          builder: (context, schedSnap) {
            if (_schedulesStream != null &&
                (schedSnap.hasError || !schedSnap.hasData)) {
              return _dataState(schedSnap, 'medication schedules');
            }
            final schedDocs = _todaySchedules(schedSnap.data);
            final now = _now;

            Map<String, dynamic>? nextDose;
            DateTime? nextDoseTime;
            for (final doc in schedDocs) {
              final data = doc.data();
              final todayTime = scheduledDoseForDay(data, now);
              if (todayTime != null) {
                if (todayTime.isAfter(now)) {
                  if (nextDoseTime == null ||
                      todayTime.isBefore(nextDoseTime)) {
                    nextDose = data;
                    nextDoseTime = todayTime;
                  }
                }
              }
            }

            String? nextDoseFormatted;
            if (nextDoseTime != null) {
              nextDoseFormatted = DateFormat('hh:mm a').format(nextDoseTime);
            }

            return Container(
              padding: const EdgeInsets.all(22),
              decoration: BoxDecoration(
                color: emerald,
                borderRadius: BorderRadius.circular(28),
                boxShadow: [
                  BoxShadow(
                    color: emerald.withValues(alpha: 0.32),
                    blurRadius: 18,
                    offset: const Offset(0, 6),
                  ),
                ],
              ),
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Row(
                    mainAxisAlignment: MainAxisAlignment.spaceBetween,
                    children: [
                      const Text(
                        'LINKED PATIENT',
                        style: TextStyle(
                          color: Colors.white,
                          fontSize: 12,
                          fontWeight: FontWeight.bold,
                          letterSpacing: 1.1,
                        ),
                      ),
                      Container(
                        padding: const EdgeInsets.symmetric(
                            horizontal: 10, vertical: 4),
                        decoration: BoxDecoration(
                          color: Colors.white.withValues(alpha: 0.25),
                          borderRadius: BorderRadius.circular(20),
                        ),
                        child: const Text(
                          'Connected',
                          style: TextStyle(
                            color: Colors.white,
                            fontSize: 11,
                            fontWeight: FontWeight.bold,
                          ),
                        ),
                      ),
                    ],
                  ),
                  const SizedBox(height: 16),
                  Row(
                    children: [
                      AppAvatar(
                        name: patientName,
                        photoUrl: photoUrl,
                        size: 52,
                        showGradientBorder: true,
                      ),
                      const SizedBox(width: 14),
                      Expanded(
                        child: Column(
                          crossAxisAlignment: CrossAxisAlignment.start,
                          children: [
                            Text(
                              patientName,
                              style: const TextStyle(
                                fontSize: 20,
                                fontWeight: FontWeight.bold,
                                color: Colors.white,
                              ),
                            ),
                            const SizedBox(height: 4),
                            if (nextDose != null)
                              Container(
                                padding: const EdgeInsets.symmetric(
                                    horizontal: 8, vertical: 3),
                                decoration: BoxDecoration(
                                  color: Colors.white.withValues(alpha: 0.18),
                                  borderRadius: BorderRadius.circular(10),
                                ),
                                child: Row(
                                  mainAxisSize: MainAxisSize.min,
                                  children: [
                                    const Icon(LucideIcons.pill,
                                        size: 13, color: Colors.white),
                                    const SizedBox(width: 5),
                                    Flexible(
                                      child: Text(
                                        '${nextDose['medicationName'] ?? 'Next Dose'} (${nextDose['dosage'] ?? ''}) · ${nextDoseFormatted ?? ''}',
                                        style: const TextStyle(
                                          fontSize: 12,
                                          fontWeight: FontWeight.w600,
                                          color: Colors.white,
                                        ),
                                        maxLines: 1,
                                        overflow: TextOverflow.ellipsis,
                                      ),
                                    ),
                                  ],
                                ),
                              )
                            else if (patientEmail.isNotEmpty)
                              Text(
                                patientEmail,
                                style: const TextStyle(
                                    fontSize: 13, color: Colors.white70),
                                maxLines: 1,
                                overflow: TextOverflow.ellipsis,
                              ),
                          ],
                        ),
                      ),
                      IconButton(
                        icon: const Icon(LucideIcons.userCog,
                            color: Colors.white, size: 20),
                        tooltip: 'Manage Pairing',
                        onPressed: () {
                          Navigator.push(
                            context,
                            MaterialPageRoute(
                                builder: (_) => const LinkedAccountScreen(
                                    isCaregiver: true)),
                          );
                        },
                      ),
                    ],
                  ),
                  const SizedBox(height: 20),
                  // Capsule button "Manage Patient"
                  SizedBox(
                    width: double.infinity,
                    height: 50,
                    child: ElevatedButton(
                      style: ElevatedButton.styleFrom(
                        backgroundColor: Colors.white,
                        foregroundColor: emerald,
                        elevation: 0,
                        shape: RoundedRectangleBorder(
                            borderRadius: BorderRadius.circular(26)),
                      ),
                      onPressed: widget.onGoToPatient,
                      child: const Row(
                        mainAxisAlignment: MainAxisAlignment.center,
                        children: [
                          Text(
                            'Manage Patient',
                            style: TextStyle(
                                fontSize: 15, fontWeight: FontWeight.bold),
                          ),
                          SizedBox(width: 6),
                          Icon(Icons.arrow_forward_rounded, size: 18),
                        ],
                      ),
                    ),
                  ),
                  const SizedBox(height: 10),
                  // Outlined Emergency Dispense button
                  SizedBox(
                    width: double.infinity,
                    height: 50,
                    child: OutlinedButton.icon(
                      style: OutlinedButton.styleFrom(
                        foregroundColor: Colors.white,
                        side:
                            const BorderSide(color: Colors.white70, width: 1.8),
                        shape: RoundedRectangleBorder(
                            borderRadius: BorderRadius.circular(26)),
                      ),
                      onPressed: _dispatchingEmergency
                          ? null
                          : _onCaregiverEmergencyDispense,
                      icon: const Icon(Icons.emergency_rounded,
                          size: 20, color: Colors.white),
                      label: const Text(
                        'Emergency Dispense',
                        style: TextStyle(
                            fontSize: 15,
                            fontWeight: FontWeight.bold,
                            color: Colors.white),
                      ),
                    ),
                  ),
                ],
              ),
            );
          },
        );
      },
    );
  }

  Widget _buildActionableAlertsBanner(
    ThemeData theme,
    bool isDark,
    Color primaryTextColor,
    Color secondaryTextColor,
    Color emerald,
  ) {
    final now = _now;

    return StreamBuilder<QuerySnapshot<Map<String, dynamic>>>(
      stream: _todayLogsStream,
      builder: (context, logsSnap) {
        if (logsSnap.hasError || !logsSnap.hasData) {
          return _dataState(logsSnap, 'patient activity');
        }
        final logs = (logsSnap.data?.docs ?? [])
            .where((doc) => _isKnownEventOnDay(doc.data(), now))
            .toList();

        final missedLogs =
            logs.where((d) => d.data()['status'] == 'missed').toList();

        return StreamBuilder<QuerySnapshot<Map<String, dynamic>>>(
          stream: _compartmentsStream,
          builder: (context, compSnap) {
            if (compSnap.hasError || !compSnap.hasData) {
              return _dataState(compSnap, 'pill inventory');
            }
            final comps = _currentCompartments(compSnap.data);
            final lowStockComps = comps
                .where((d) =>
                    (d.data()['medicationName'] as String? ?? '')
                        .trim()
                        .isNotEmpty &&
                    (d.data()['stockCount'] as int? ?? 0) <= 5)
                .toList();

            final hasMissed = missedLogs.isNotEmpty;
            final hasLowStock = lowStockComps.isNotEmpty;

            if (hasMissed) {
              final lastMissed = missedLogs.first.data();
              final medName = lastMissed['medicationName'] ?? 'Medication';
              return Container(
                padding: const EdgeInsets.all(16),
                decoration: BoxDecoration(
                  color: isDark
                      ? const Color(0xFF451A1A)
                      : const Color(0xFFFEF2F2),
                  borderRadius: BorderRadius.circular(22),
                  border: Border.all(color: const Color(0xFFFCA5A5)),
                ),
                child: Row(
                  children: [
                    Container(
                      width: 40,
                      height: 40,
                      decoration: const BoxDecoration(
                          color: Color(0xFFFEE2E2), shape: BoxShape.circle),
                      child: const Icon(LucideIcons.alertTriangle,
                          color: Color(0xFFEF4444), size: 20),
                    ),
                    const SizedBox(width: 14),
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          const Text(
                            'Action Required: Missed Dose',
                            style: TextStyle(
                                fontWeight: FontWeight.bold,
                                fontSize: 14,
                                color: Color(0xFFDC2626)),
                          ),
                          const SizedBox(height: 2),
                          Text(
                            'Patient missed $medName scheduled for today.',
                            style: TextStyle(
                                fontSize: 12,
                                color:
                                    primaryTextColor.withValues(alpha: 0.75)),
                          ),
                        ],
                      ),
                    ),
                  ],
                ),
              );
            }

            if (hasLowStock) {
              final lowCount = lowStockComps.length;
              return Container(
                padding: const EdgeInsets.all(16),
                decoration: BoxDecoration(
                  color: isDark
                      ? const Color(0xFF451A03)
                      : const Color(0xFFFEF3C7),
                  borderRadius: BorderRadius.circular(22),
                  border: Border.all(color: const Color(0xFFFDE68A)),
                ),
                child: Row(
                  children: [
                    Container(
                      width: 40,
                      height: 40,
                      decoration: const BoxDecoration(
                          color: Color(0xFFFEF3C7), shape: BoxShape.circle),
                      child: const Icon(Icons.inventory_2_outlined,
                          color: Color(0xFFD97706), size: 20),
                    ),
                    const SizedBox(width: 14),
                    Expanded(
                      child: Column(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          Text(
                            'Refill Needed: $lowCount Low Compartment${lowCount > 1 ? 's' : ''}',
                            style: const TextStyle(
                                fontWeight: FontWeight.bold,
                                fontSize: 14,
                                color: Color(0xFFB45309)),
                          ),
                          const SizedBox(height: 2),
                          Text(
                            'Pills are running low in the SmartDose dispenser.',
                            style: TextStyle(
                                fontSize: 12,
                                color:
                                    primaryTextColor.withValues(alpha: 0.75)),
                          ),
                        ],
                      ),
                    ),
                  ],
                ),
              );
            }

            // All clear banner
            return Container(
              padding: const EdgeInsets.all(14),
              decoration: BoxDecoration(
                color:
                    isDark ? const Color(0xFF1E2D25) : const Color(0xFFE8F8F0),
                borderRadius: BorderRadius.circular(20),
                border: Border.all(color: emerald.withValues(alpha: 0.25)),
              ),
              child: Row(
                children: [
                  const Icon(LucideIcons.checkCircle2,
                      color: Color(0xFF10B981), size: 20),
                  const SizedBox(width: 12),
                  Expanded(
                    child: Text(
                      'All on track: Patient medication routine is up to date today.',
                      style: TextStyle(
                        fontSize: 13,
                        fontWeight: FontWeight.bold,
                        color: isDark
                            ? const Color(0xFFA7F3D0)
                            : const Color(0xFF065F46),
                      ),
                    ),
                  ),
                ],
              ),
            );
          },
        );
      },
    );
  }

  Widget _buildMedicationMonitoringSection(
    ThemeData theme,
    bool isDark,
    Color primaryTextColor,
    Color secondaryTextColor,
    Color emerald,
  ) {
    final cardBgColor = theme.cardTheme.color ?? theme.colorScheme.surface;
    final now = _now;

    return StreamBuilder<QuerySnapshot<Map<String, dynamic>>>(
      stream: _schedulesStream,
      builder: (context, schedSnap) {
        if (schedSnap.hasError || !schedSnap.hasData) {
          return _dataState(schedSnap, 'medication schedules');
        }
        final schedDocs = _todaySchedules(schedSnap.data);
        final totalScheduled = schedDocs.length;

        // Upcoming dose
        Map<String, dynamic>? nextDose;
        for (final doc in schedDocs) {
          final data = doc.data();
          final todayTime = scheduledDoseForDay(data, now);
          if (todayTime != null) {
            if (todayTime.isAfter(now)) {
              nextDose = data;
              break;
            }
          }
        }

        return StreamBuilder<QuerySnapshot<Map<String, dynamic>>>(
          stream: _todayLogsStream,
          builder: (context, logsSnap) {
            if (logsSnap.hasError || !logsSnap.hasData) {
              return _dataState(logsSnap, 'patient activity');
            }
            final logs = (logsSnap.data?.docs ?? [])
                .where((doc) => _isKnownEventOnDay(doc.data(), now))
                .toList();

            final taken =
                logs.where((doc) => isRecordedIntake(doc.data())).length;
            final loggedMissed =
                logs.where((d) => d.data()['status'] == 'missed').length;
            final unloggedOverdue = schedDocs.where((doc) {
              final data = doc.data();
              final scheduledToday = scheduledDoseForDay(data, now);
              if (scheduledToday == null ||
                  !scheduledToday
                      .isBefore(now.subtract(const Duration(minutes: 30)))) {
                return false;
              }
              final medName =
                  (data['medicationName'] as String? ?? '').trim().toLowerCase();
              final hasMatchingLog = logs.any((logDoc) {
                final log = logDoc.data();
                final logTs = log['timestamp'] as Timestamp?;
                if (logTs == null) return false;
                final logTime = logTs.toDate();
                final sameMed = log['scheduleId'] == doc.id ||
                    (medName.isNotEmpty &&
                        (log['medicationName'] as String? ?? '')
                                .trim()
                                .toLowerCase() ==
                            medName);
                return sameMed &&
                    logTime.difference(scheduledToday).abs().inMinutes <= 60;
              });
              return !hasMatchingLog;
            }).length;
            final missed = loggedMissed + unloggedOverdue;
            final progress = totalScheduled > 0
                ? (taken / totalScheduled).clamp(0.0, 1.0)
                : 0.0;
            final pct =
                totalScheduled > 0 ? '${(progress * 100).round()}%' : '—';

            return Column(
              crossAxisAlignment: CrossAxisAlignment.start,
              children: [
                Row(
                  mainAxisAlignment: MainAxisAlignment.spaceBetween,
                  children: [
                    Text(
                      'Today\'s Adherence',
                      style: TextStyle(
                          fontSize: 18,
                          fontWeight: FontWeight.bold,
                          color: primaryTextColor),
                    ),
                    GestureDetector(
                      onTap: widget.onGoToHistory,
                      child: Text(
                        'Detailed Logs',
                        style: TextStyle(
                            fontSize: 13,
                            fontWeight: FontWeight.bold,
                            color: emerald),
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 14),

                // Adherence card with circular progress
                Container(
                  padding: const EdgeInsets.all(20),
                  decoration: BoxDecoration(
                    color: cardBgColor,
                    borderRadius: BorderRadius.circular(28),
                    boxShadow: [
                      BoxShadow(
                        color: Colors.black
                            .withValues(alpha: isDark ? 0.25 : 0.04),
                        blurRadius: 14,
                        offset: const Offset(0, 4),
                      ),
                    ],
                  ),
                  child: Row(
                    children: [
                      SizedBox(
                        width: 95,
                        height: 95,
                        child: Stack(
                          alignment: Alignment.center,
                          children: [
                            SizedBox(
                              width: 85,
                              height: 85,
                              child: CircularProgressIndicator(
                                value: progress,
                                strokeWidth: 10,
                                backgroundColor: isDark
                                    ? const Color(0xFF064E3B)
                                    : const Color(0xFFD1FAE5),
                                valueColor:
                                    AlwaysStoppedAnimation<Color>(emerald),
                                strokeCap: StrokeCap.round,
                              ),
                            ),
                            Column(
                              mainAxisAlignment: MainAxisAlignment.center,
                              children: [
                                Text(
                                  pct,
                                  style: TextStyle(
                                      fontSize: 20,
                                      fontWeight: FontWeight.bold,
                                      color: primaryTextColor),
                                ),
                                Text(
                                  'Taken',
                                  style: TextStyle(
                                      fontSize: 11, color: secondaryTextColor),
                                ),
                              ],
                            ),
                          ],
                        ),
                      ),
                      const SizedBox(width: 20),
                      Expanded(
                        child: Column(
                          children: [
                            _buildProgressRow(
                                const Color(0xFF10B981),
                                'Doses Taken',
                                '$taken of $totalScheduled',
                                primaryTextColor,
                                secondaryTextColor),
                            const SizedBox(height: 10),
                            _buildProgressRow(
                                const Color(0xFFEF4444),
                                'Missed Doses',
                                '$missed',
                                primaryTextColor,
                                secondaryTextColor),
                            const SizedBox(height: 10),
                            _buildProgressRow(
                              const Color(0xFF3B82F6),
                              'Next Dose',
                              nextDose != null
                                  ? (nextDose['medicationName'] ?? 'Scheduled')
                                  : 'None remaining',
                              primaryTextColor,
                              secondaryTextColor,
                            ),
                          ],
                        ),
                      ),
                    ],
                  ),
                ),

                // Next scheduled dose card (read-only for caregiver, NO Dispense Now button)
                if (nextDose != null) ...[
                  const SizedBox(height: 14),
                  Container(
                    padding: const EdgeInsets.all(16),
                    decoration: BoxDecoration(
                      color: isDark
                          ? const Color(0xFF1E2D25)
                          : const Color(0xFFE8F8F0),
                      borderRadius: BorderRadius.circular(22),
                      border:
                          Border.all(color: emerald.withValues(alpha: 0.25)),
                    ),
                    child: Row(
                      children: [
                        Container(
                          width: 44,
                          height: 44,
                          decoration: const BoxDecoration(
                            color: Colors.white,
                            shape: BoxShape.circle,
                          ),
                          child:
                              Icon(LucideIcons.clock, color: emerald, size: 22),
                        ),
                        const SizedBox(width: 14),
                        Expanded(
                          child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(
                                nextDose['medicationName'] ?? 'Medication',
                                style: TextStyle(
                                  fontSize: 16,
                                  fontWeight: FontWeight.bold,
                                  color: isDark
                                      ? Colors.white
                                      : const Color(0xFF1F2937),
                                ),
                              ),
                              Text(
                                '${nextDose['dosage'] ?? ''} · ${nextDose['compartment'] ?? 'C1'}',
                                style: TextStyle(
                                  fontSize: 12,
                                  color: isDark
                                      ? Colors.white70
                                      : const Color(0xFF4B5563),
                                ),
                              ),
                            ],
                          ),
                        ),
                        Container(
                          padding: const EdgeInsets.symmetric(
                              horizontal: 10, vertical: 4),
                          decoration: BoxDecoration(
                            color: emerald,
                            borderRadius: BorderRadius.circular(12),
                          ),
                          child: const Text(
                            'Scheduled',
                            style: TextStyle(
                                fontSize: 11,
                                fontWeight: FontWeight.bold,
                                color: Colors.white),
                          ),
                        ),
                      ],
                    ),
                  ),
                ],
              ],
            );
          },
        );
      },
    );
  }

  Widget _buildProgressRow(Color dotColor, String label, String value,
      Color primaryTextColor, Color secondaryTextColor) {
    return Row(
      children: [
        Container(
            width: 8,
            height: 8,
            decoration: BoxDecoration(color: dotColor, shape: BoxShape.circle)),
        const SizedBox(width: 8),
        Expanded(
            child: Text(label,
                style: TextStyle(fontSize: 13, color: secondaryTextColor))),
        Text(value,
            style: TextStyle(
                fontSize: 13,
                fontWeight: FontWeight.bold,
                color: primaryTextColor)),
      ],
    );
  }

  Widget _buildInventoryOverviewSection(
    ThemeData theme,
    bool isDark,
    Color primaryTextColor,
    Color secondaryTextColor,
    Color emerald,
  ) {
    final cardBgColor = theme.cardTheme.color ?? theme.colorScheme.surface;

    return StreamBuilder<QuerySnapshot<Map<String, dynamic>>>(
      stream: _compartmentsStream,
      builder: (context, compSnap) {
        if (compSnap.hasError || !compSnap.hasData) {
          return _dataState(compSnap, 'pill inventory');
        }
        final comps = _currentCompartments(compSnap.data);
        final total = comps.length;
        final lowStock = comps
            .where((d) =>
                (d.data()['stockCount'] as int? ?? 0) <= 5 &&
                (d.data()['stockCount'] as int? ?? 0) > 0)
            .length;
        final empty = comps
            .where((d) => (d.data()['stockCount'] as int? ?? 0) == 0)
            .length;
        final wellStocked = total - lowStock - empty;

        return Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              mainAxisAlignment: MainAxisAlignment.spaceBetween,
              children: [
                Text(
                  'Dispenser Pill Inventory',
                  style: TextStyle(
                      fontSize: 18,
                      fontWeight: FontWeight.bold,
                      color: primaryTextColor),
                ),
                GestureDetector(
                  onTap: widget.onGoToInventory,
                  child: Text(
                    'Manage & Refill',
                    style: TextStyle(
                        fontSize: 13,
                        fontWeight: FontWeight.bold,
                        color: emerald),
                  ),
                ),
              ],
            ),
            const SizedBox(height: 14),
            Container(
              padding: const EdgeInsets.all(18),
              decoration: BoxDecoration(
                color: cardBgColor,
                borderRadius: BorderRadius.circular(24),
                boxShadow: [
                  BoxShadow(
                    color: Colors.black.withValues(alpha: isDark ? 0.25 : 0.04),
                    blurRadius: 12,
                    offset: const Offset(0, 4),
                  ),
                ],
              ),
              child: Row(
                mainAxisAlignment: MainAxisAlignment.spaceAround,
                children: [
                  _summaryPill('$total', 'Total', LucideIcons.layers,
                      primaryTextColor, secondaryTextColor),
                  _summaryDivider(),
                  _summaryPill('$wellStocked', 'Good', LucideIcons.checkCheck,
                      const Color(0xFF10B981), secondaryTextColor),
                  _summaryDivider(),
                  _summaryPill('$lowStock', 'Low', LucideIcons.alertCircle,
                      const Color(0xFFF59E0B), secondaryTextColor),
                  _summaryDivider(),
                  _summaryPill('$empty', 'Empty', LucideIcons.xCircle,
                      const Color(0xFFEF4444), secondaryTextColor),
                ],
              ),
            ),
          ],
        );
      },
    );
  }

  Widget _summaryPill(String count, String label, IconData icon, Color color,
      Color secondaryTextColor) {
    return Column(
      children: [
        Icon(icon, color: color, size: 20),
        const SizedBox(height: 4),
        Text(count,
            style: TextStyle(
                fontSize: 18, fontWeight: FontWeight.w900, color: color)),
        Text(label, style: TextStyle(fontSize: 11, color: secondaryTextColor)),
      ],
    );
  }

  Widget _summaryDivider() {
    return Container(
        width: 1, height: 36, color: Colors.grey.withValues(alpha: 0.25));
  }

  Widget _buildCaregiverQuickActions(
    ThemeData theme,
    bool isDark,
    Color primaryTextColor,
    Color emerald,
  ) {
    final actions = [
      {
        'icon': LucideIcons.calendarDays,
        'label': 'Medication\nSchedule',
        'color': emerald,
        'cb': widget.onGoToPatient,
      },
      {
        'icon': Icons.inventory_2_outlined,
        'label': 'Pill\nInventory',
        'color': emerald,
        'cb': widget.onGoToInventory,
      },
      {
        'icon': LucideIcons.libraryBig,
        'label': 'Adherence\nHistory',
        'color': emerald,
        'cb': widget.onGoToHistory,
      },
      {
        'icon': LucideIcons.usersRound,
        'label': 'Emergency\nContacts',
        'color': emerald,
        'cb': () => Navigator.push(
              context,
              MaterialPageRoute(
                builder: (_) => EmergencyContactsScreen(
                    patientUid: widget.patientUid, isCaregiver: true),
              ),
            ),
      },
    ];

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text(
          'Caregiver Quick Actions',
          style: TextStyle(
              fontSize: 18,
              fontWeight: FontWeight.bold,
              color: primaryTextColor),
        ),
        const SizedBox(height: 16),
        Row(
          mainAxisAlignment: MainAxisAlignment.spaceBetween,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: actions.map((a) {
            return Expanded(
              child: GestureDetector(
                onTap: a['cb'] as VoidCallback,
                child: Column(
                  children: [
                    Builder(
                      builder: (context) {
                        final color = a['color'] as Color? ?? emerald;
                        final isRed = color == const Color(0xFFEF4444);
                        return Container(
                          width: 58,
                          height: 58,
                          decoration: BoxDecoration(
                            color: isRed
                                ? (isDark
                                    ? const Color(0xFF381212)
                                    : const Color(0xFFFEE2E2))
                                : (isDark
                                    ? const Color(0xFF1E2D25)
                                    : const Color(0xFFE8F8F0)),
                            shape: BoxShape.circle,
                            boxShadow: [
                              BoxShadow(
                                color: color.withValues(
                                    alpha: isDark ? 0.2 : 0.12),
                                blurRadius: 10,
                                offset: const Offset(0, 3),
                              ),
                            ],
                          ),
                          child: Icon(a['icon'] as IconData,
                              color: color, size: 24),
                        );
                      },
                    ),
                    const SizedBox(height: 8),
                    Text(
                      a['label'] as String,
                      textAlign: TextAlign.center,
                      style: TextStyle(
                        fontSize: 12,
                        fontWeight: FontWeight.w600,
                        color: primaryTextColor,
                        height: 1.25,
                      ),
                    ),
                  ],
                ),
              ),
            );
          }).toList(),
        ),
      ],
    );
  }

  Widget _buildRecentActivitySection(
    ThemeData theme,
    bool isDark,
    Color primaryTextColor,
    Color secondaryTextColor,
    Color emerald,
  ) {
    final cardBgColor = theme.cardTheme.color ?? theme.colorScheme.surface;

    return StreamBuilder<QuerySnapshot<Map<String, dynamic>>>(
      stream: _todayLogsStream,
      builder: (context, logsSnap) {
        if (logsSnap.hasError || !logsSnap.hasData) {
          return _dataState(logsSnap, 'patient activity');
        }
        final allLogs = [...(logsSnap.data?.docs ?? [])]..sort((a, b) {
            final tsA = a.data()['timestamp'] as Timestamp?;
            final tsB = b.data()['timestamp'] as Timestamp?;
            if (tsA == null && tsB == null) return 0;
            if (tsA == null) return 1;
            if (tsB == null) return -1;
            return tsB.compareTo(tsA);
          });

        final recentLogs = allLogs.take(4).toList();

        return Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            Row(
              mainAxisAlignment: MainAxisAlignment.spaceBetween,
              children: [
                Text(
                  'Patient Activity Logs',
                  style: TextStyle(
                      fontSize: 18,
                      fontWeight: FontWeight.bold,
                      color: primaryTextColor),
                ),
                GestureDetector(
                  onTap: widget.onGoToHistory,
                  child: Text(
                    'Full History',
                    style: TextStyle(
                        fontSize: 13,
                        fontWeight: FontWeight.bold,
                        color: emerald),
                  ),
                ),
              ],
            ),
            const SizedBox(height: 14),
            Container(
              decoration: BoxDecoration(
                color: cardBgColor,
                borderRadius: BorderRadius.circular(24),
                boxShadow: [
                  BoxShadow(
                    color: Colors.black.withValues(alpha: isDark ? 0.25 : 0.04),
                    blurRadius: 12,
                    offset: const Offset(0, 4),
                  ),
                ],
              ),
              child: recentLogs.isEmpty
                  ? Padding(
                      padding: const EdgeInsets.all(24.0),
                      child: Center(
                        child: Text(
                          'No recent activity logs recorded yet today.',
                          style: TextStyle(
                              fontSize: 13, color: secondaryTextColor),
                        ),
                      ),
                    )
                  : Column(
                      children: List.generate(recentLogs.length, (i) {
                        final doc = recentLogs[i];
                        final data = doc.data();
                        final medName =
                            data['medicationName'] as String? ?? 'Medication';
                        final status = doseOutcome(data);
                        final ts = data['timestamp'] as Timestamp?;
                        final timeStr =
                            ts != null && data['eventTimeKnown'] != false
                                ? DateFormat('hh:mm a').format(ts.toDate())
                                : 'Time unknown';

                        final isTaken = status == 'taken' || status == 'late';
                        final isDispensed = status == 'dispensed';
                        final statusLabel = const {
                              'taken': 'Taken',
                              'late': 'Taken Late',
                              'dispensed': 'Dispensed',
                              'partial': 'Partial',
                              'missed': 'Missed',
                              'unconfirmed': 'Unconfirmed',
                              'dispense_blocked': 'Blocked',
                              'refilled': 'Refilled',
                              'failed': 'Failed',
                              'rejected': 'Rejected',
                              'expired': 'Expired',
                              'pending': 'Pending',
                              'processing': 'Processing',
                              'requested': 'Requested',
                            }[status] ??
                            'Unknown';
                        final actionLabel = const {
                              'taken': 'Dose taken',
                              'late': 'Dose taken late',
                              'dispensed': 'Dose dispensed',
                              'partial': 'Partial dispense',
                              'missed': 'Dose missed',
                              'unconfirmed': 'Release unconfirmed',
                              'dispense_blocked': 'Dispense blocked',
                              'refilled': 'Slot refilled',
                              'failed': 'Dispense failed',
                              'rejected': 'Dispense rejected',
                              'expired': 'Dose expired',
                              'pending': 'Dispense pending',
                              'processing': 'Dispense processing',
                              'requested': 'Dispense requested',
                            }[status] ??
                            'Status unknown';
                        final color = isTaken
                            ? const Color(0xFF10B981)
                            : isDispensed
                                ? const Color(0xFF3B82F6)
                                : const Color(0xFFEF4444);

                        return Column(
                          children: [
                            Padding(
                              padding: const EdgeInsets.symmetric(
                                  horizontal: 16, vertical: 12),
                              child: Row(
                                children: [
                                  Container(
                                    width: 38,
                                    height: 38,
                                    decoration: BoxDecoration(
                                      color: color.withValues(alpha: 0.12),
                                      shape: BoxShape.circle,
                                    ),
                                    child: Icon(
                                      isTaken
                                          ? Icons.check_rounded
                                          : isDispensed
                                              ? Icons.sensors_rounded
                                              : Icons.close_rounded,
                                      color: color,
                                      size: 18,
                                    ),
                                  ),
                                  const SizedBox(width: 12),
                                  Expanded(
                                    child: Column(
                                      crossAxisAlignment:
                                          CrossAxisAlignment.start,
                                      children: [
                                        Text(
                                          medName,
                                          style: TextStyle(
                                              fontSize: 14,
                                              fontWeight: FontWeight.bold,
                                              color: primaryTextColor),
                                        ),
                                        Text(
                                          '$actionLabel at $timeStr',
                                          style: TextStyle(
                                              fontSize: 12,
                                              color: secondaryTextColor),
                                        ),
                                      ],
                                    ),
                                  ),
                                  Container(
                                    padding: const EdgeInsets.symmetric(
                                        horizontal: 8, vertical: 3),
                                    decoration: BoxDecoration(
                                      color: color.withValues(alpha: 0.12),
                                      borderRadius: BorderRadius.circular(10),
                                    ),
                                    child: Text(
                                      statusLabel,
                                      style: TextStyle(
                                          fontSize: 11,
                                          fontWeight: FontWeight.bold,
                                          color: color),
                                    ),
                                  ),
                                ],
                              ),
                            ),
                            if (i < recentLogs.length - 1)
                              Divider(
                                  height: 1,
                                  indent: 64,
                                  endIndent: 16,
                                  color: theme.dividerColor),
                          ],
                        );
                      }),
                    ),
            ),
          ],
        );
      },
    );
  }
}
