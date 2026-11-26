import 'package:smartdose/services/dose_outcome.dart';
import 'dart:async';
import 'package:flutter/material.dart';
import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:firebase_auth/firebase_auth.dart';
import 'package:intl/intl.dart';
import 'package:smartdose/services/hardware_service.dart';
import 'package:smartdose/services/emergency_follow_up_service.dart';
import 'package:smartdose/shared/widgets/emergency_compartment_dialog.dart';
import 'camera_feed_screen.dart';
import 'package:lucide_icons_flutter/lucide_icons.dart';
import 'package:smartdose/shared/widgets/smartdose_loading.dart';
import 'package:smartdose/shared/widgets/app_avatar.dart';
import '../../pairing/screens/emergency_contacts_screen.dart';
import '../../pairing/screens/pair_caregiver_screen.dart';
import 'package:smartdose/services/medication_schedule.dart';
import 'package:smartdose/services/initial_data_stream.dart';

class PatientHomeTab extends StatefulWidget {
  final String displayName;
  final String userInitials;
  final VoidCallback onGoToMeds;
  final VoidCallback onGoToHistory;
  final VoidCallback onGoToAlerts;
  final VoidCallback onGoToProfile;
  final VoidCallback? onGoToInventory;
  final int unreadCount;
  final bool isCaregiver;
  final String? patientUid;
  final FirebaseFirestore? firestore;
  final String? Function()? currentUserUid;
  final Duration loadTimeout;
  final DateTime Function()? now;

  const PatientHomeTab({
    super.key,
    required this.displayName,
    required this.userInitials,
    required this.onGoToMeds,
    required this.onGoToHistory,
    required this.onGoToAlerts,
    required this.onGoToProfile,
    this.onGoToInventory,
    required this.unreadCount,
    this.isCaregiver = false,
    this.patientUid,
    this.firestore,
    this.currentUserUid,
    this.loadTimeout = const Duration(seconds: 12),
    this.now,
  });

  @override
  State<PatientHomeTab> createState() => _PatientHomeTabState();
}

class _PatientHomeTabState extends State<PatientHomeTab> {
  Timer? _countdownTimer;
  Map<String, dynamic>? _nextMed;
  bool _dispatchingEmergency = false;
  StreamSubscription? _deviceSub;
  String? _deviceId;
  Object? _deviceLoadError;
  bool _deviceLoading = true;
  int _scopeGeneration = 0;

  Stream<QuerySnapshot<Map<String, dynamic>>>? _schedulesStream;
  Stream<QuerySnapshot<Map<String, dynamic>>>? _todayLogsStream;
  Stream<QuerySnapshot<Map<String, dynamic>>>? _compartmentsStream;
  Stream<DocumentSnapshot<Map<String, dynamic>>>? _userDocStream;

  FirebaseFirestore get _db => widget.firestore ?? FirebaseFirestore.instance;
  DateTime get _now => widget.now?.call() ?? DateTime.now();
  String? get _uid {
    final selected = widget.patientUid?.trim();
    if (selected != null && selected.isNotEmpty) return selected;
    if (widget.isCaregiver) return null;
    return widget.currentUserUid != null
        ? widget.currentUserUid!()
        : FirebaseAuth.instance.currentUser?.uid;
  }

  String? get _authPhotoUrl => widget.currentUserUid != null
      ? null
      : FirebaseAuth.instance.currentUser?.photoURL;

  @override
  void initState() {
    super.initState();
    _initStreams();
    _startCountdown();
    _initDeviceStream();
  }

  @override
  void didUpdateWidget(PatientHomeTab oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.patientUid != widget.patientUid) {
      _initStreams();
      _initDeviceStream();
    }
  }

  @override
  void dispose() {
    _scopeGeneration++;
    _countdownTimer?.cancel();
    _deviceSub?.cancel();
    super.dispose();
  }

  Future<void> _initDeviceStream() async {
    final generation = ++_scopeGeneration;
    final uid = _uid;
    await _deviceSub?.cancel();
    if (!mounted || generation != _scopeGeneration || _uid != uid) return;
    _deviceId = null;
    _deviceLoadError = null;
    _deviceLoading = uid != null;
    if (uid == null) return;
    _deviceSub = withInitialDataDeadline(
            _db.collection('users').doc(uid).snapshots(),
            timeout: widget.loadTimeout)
        .listen((snapshot) {
      if (!mounted || _uid != uid || generation != _scopeGeneration) return;
      final rawDeviceId = snapshot.data()?['deviceId'] as String?;
      final deviceId =
          rawDeviceId?.trim().isNotEmpty == true ? rawDeviceId!.trim() : null;
      setState(() {
        _deviceLoading = false;
        _deviceLoadError = null;
        if (_deviceId != deviceId || _schedulesStream == null) {
          _deviceId = deviceId;
          _nextMed = null;
          _schedulesStream = deviceId == null
              ? null
              : withInitialDataDeadline(
                  _db
                      .collection('schedules')
                      .where('patientUid', isEqualTo: uid)
                      .where('deviceId', isEqualTo: deviceId)
                      .snapshots(),
                  timeout: widget.loadTimeout);
          _todayLogsStream = deviceId == null
              ? null
              : withInitialDataDeadline(
                  _db
                      .collection('dispensingLogs')
                      .where('patientUid', isEqualTo: uid)
                      .where('deviceId', isEqualTo: deviceId)
                      .snapshots(),
                  timeout: widget.loadTimeout);
          _compartmentsStream = deviceId == null
              ? null
              : withInitialDataDeadline(
                  _db
                      .collection('compartments')
                      .where('patientUid', isEqualTo: uid)
                      .where('deviceId', isEqualTo: deviceId)
                      .snapshots(),
                  timeout: widget.loadTimeout);
        }
      });
    }, onError: (Object error) {
      if (mounted && generation == _scopeGeneration && _uid == uid) {
        setState(() {
          _deviceId = null;
          _deviceLoading = false;
          _deviceLoadError = error;
          _schedulesStream = null;
          _todayLogsStream = null;
          _compartmentsStream = null;
          _nextMed = null;
        });
      }
    });
  }

  void _startCountdown() {
    _countdownTimer = Timer.periodic(const Duration(seconds: 1), (_) {
      if (_nextMed != null && mounted) setState(() {});
    });
  }

  void _initStreams() {
    final uid = _uid;
    _deviceLoading = uid != null;
    _nextMed = null;
    _schedulesStream = null;
    _todayLogsStream = null;
    _compartmentsStream = null;
    _userDocStream = null;
    if (uid == null) return;
    _userDocStream = withInitialDataDeadline(
        _db.collection('users').doc(uid).snapshots(),
        timeout: widget.loadTimeout);
  }

  String get _greeting {
    final hour = _now.hour;
    if (hour < 12) return 'Good morning';
    if (hour < 17) return 'Good afternoon';
    return 'Good evening';
  }

  String _formatCountdown(Duration d) {
    if (d == Duration.zero) return 'Due now';
    final h = d.inHours;
    final m = d.inMinutes % 60;
    final s = d.inSeconds % 60;
    if (h > 0) return 'In ${h}h ${m}m';
    if (m > 0) return 'In ${m}m ${s}s';
    return 'In ${s}s';
  }

  Future<void> _onEmergencyDispense() async {
    final uid = _uid;
    if (uid == null) return;
    if (_dispatchingEmergency) return;
    final patientName = widget.displayName;
    final initiatedBy = widget.isCaregiver ? 'caregiver' : 'patient';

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
        _uid != uid ||
        _deviceId != deviceId) {
      return;
    }
    setState(() => _dispatchingEmergency = true);
    String? requestId;
    final followUp = EmergencyFollowUpService(
      firestore: _db,
      timeout: widget.loadTimeout,
      onError: (_) {
        if (mounted && _uid == uid && _deviceId == deviceId) {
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
      if (!mounted || _uid != uid || _deviceId != deviceId) return;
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
            'initiatedBy': initiatedBy,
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
      );
      if (mounted && _uid == uid) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: const Text('ESP32 confirmed the emergency dose dispense.'),
            backgroundColor: const Color(0xFFDC2626),
            behavior: SnackBarBehavior.floating,
            shape:
                RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
          ),
        );
      }
    } catch (error) {
      if (requestId != null) {
        final outcomeUnknown =
            error is HardwareCommandException && error.outcomeUnknown;
        followUp.recordOutcome(
            requestId!, outcomeUnknown ? 'unknown' : 'failed');
      }
      if (mounted && _uid == uid) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text('Emergency dispense: $error'),
            backgroundColor: Colors.red.shade700,
          ),
        );
      }
    } finally {
      if (mounted) setState(() => _dispatchingEmergency = false);
    }
  }

  Widget _buildDataNotice(String message, {bool loading = false}) {
    return SingleChildScrollView(
      padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 16),
      child: Column(children: [
        _buildHeader(),
        const SizedBox(height: 20),
        Text(message, textAlign: TextAlign.center),
        const SizedBox(height: 12),
        if (loading)
          const SmartDoseLoading(size: 80)
        else
          FilledButton(
              onPressed: () {
                setState(() {
                  _deviceLoading = true;
                  _initStreams();
                  _initDeviceStream();
                });
              },
              child: const Text('Retry')),
        const SizedBox(height: 24),
        _buildQuickActions(0, 0),
      ]),
    );
  }

  @override
  Widget build(BuildContext context) {
    if (_deviceLoading) {
      return _buildDataNotice('Loading your dispenser...', loading: true);
    }
    if (_deviceLoadError != null) {
      return _buildDataNotice(
          'Could not load your dispenser. Check your connection and try again.');
    }
    return StreamBuilder<QuerySnapshot<Map<String, dynamic>>>(
      stream: _schedulesStream,
      builder: (context, schedSnap) {
        if (schedSnap.hasError) {
          return _buildDataNotice('Could not load medication schedules.');
        }
        if (!schedSnap.hasData &&
            schedSnap.connectionState == ConnectionState.waiting) {
          return _buildDataNotice('Loading medication schedules...',
              loading: true);
        }
        final allSchedDocs = schedSnap.data?.docs ?? [];
        final now = _now;
        final todayStart = DateTime(now.year, now.month, now.day);
        final todayEnd = todayStart.add(const Duration(days: 1));

        final schedDocs = allSchedDocs.where((doc) {
          final data = doc.data();
          return data['patientUid'] == _uid &&
              data['deviceId'] == _deviceId &&
              scheduledDoseForDay(data, todayStart) != null;
        }).toList();
        schedDocs.sort((a, b) => scheduledDoseForDay(a.data(), todayStart)!
            .compareTo(scheduledDoseForDay(b.data(), todayStart)!));
        // Find next upcoming medication whose scheduled time is strictly in the future
        Map<String, dynamic>? upcomingMed;
        for (final doc in schedDocs) {
          final data = doc.data();
          final ts = data['scheduledTime'] as Timestamp?;
          if (ts != null) {
            final t = ts.toDate();
            final todayTime =
                DateTime(now.year, now.month, now.day, t.hour, t.minute);
            if (todayTime.isAfter(now)) {
              upcomingMed = {
                ...data,
                'id': doc.id,
                'scheduledTime': Timestamp.fromDate(todayTime)
              };
              break;
            }
          }
        }

        if (upcomingMed != null &&
            (_nextMed?['id'] != upcomingMed['id'] ||
                _nextMed?['scheduledTime'] != upcomingMed['scheduledTime'])) {
          WidgetsBinding.instance.addPostFrameCallback((_) {
            if (mounted) setState(() => _nextMed = upcomingMed);
          });
        } else if (upcomingMed == null && _nextMed != null) {
          WidgetsBinding.instance.addPostFrameCallback((_) {
            if (mounted) setState(() => _nextMed = null);
          });
        }

        return StreamBuilder<QuerySnapshot<Map<String, dynamic>>>(
          stream: _todayLogsStream,
          builder: (context, logsSnap) {
            if (logsSnap.hasError) {
              return _buildDataNotice('Could not load medication activity.');
            }
            if (!logsSnap.hasData &&
                logsSnap.connectionState == ConnectionState.waiting) {
              return _buildDataNotice('Loading medication activity...',
                  loading: true);
            }
            final allLogsDocs = logsSnap.data?.docs ?? [];
            final logs = allLogsDocs.where((doc) {
              final data = doc.data();
              final ts = data['timestamp'] as Timestamp?;
              if (ts == null) return false;
              final date = ts.toDate();
              return data['patientUid'] == _uid &&
                  data['deviceId'] == _deviceId &&
                  (date.isAfter(
                          todayStart.subtract(const Duration(seconds: 1))) ||
                      date.isAtSameMomentAs(todayStart)) &&
                  date.isBefore(todayEnd);
            }).toList();

            final taken = logs
                .where((d) =>
                    d.data()['eventTimeKnown'] != false &&
                    isRecordedIntake(d.data()))
                .length;
            final loggedMissed = logs
                .where((d) =>
                    d.data()['eventTimeKnown'] != false &&
                    d.data()['status'] == 'missed')
                .length;
            final unloggedOverdue = schedDocs.where((doc) {
              final data = doc.data();
              final ts = data['scheduledTime'] as Timestamp?;
              if (ts == null) return false;
              final schedDate = ts.toDate();
              final scheduledToday = DateTime(
                now.year,
                now.month,
                now.day,
                schedDate.hour,
                schedDate.minute,
              );
              if (!scheduledToday
                  .isBefore(now.subtract(const Duration(minutes: 30)))) {
                return false;
              }
              final medName =
                  (data['medicationName'] as String? ?? '').trim().toLowerCase();
              final hasMatchingLog = logs.any((logDoc) {
                final log = logDoc.data();
                if (log['eventTimeKnown'] == false) return false;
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
            final total = schedDocs.isEmpty ? 0 : schedDocs.length;
            final progress = total > 0 ? (taken / total).clamp(0.0, 1.0) : 0.0;

            return StreamBuilder<QuerySnapshot<Map<String, dynamic>>>(
              stream: _compartmentsStream,
              builder: (context, compSnap) {
                if (compSnap.hasError) {
                  return _buildDataNotice('Could not load pill inventory.');
                }
                if (!compSnap.hasData &&
                    compSnap.connectionState == ConnectionState.waiting) {
                  return _buildDataNotice('Loading pill inventory...',
                      loading: true);
                }
                final compDocs = (compSnap.data?.docs ?? [])
                    .where((doc) =>
                        doc.data()['patientUid'] == _uid &&
                        doc.data()['deviceId'] == _deviceId)
                    .toList();
                final lowStockCount = compDocs
                    .where((d) =>
                        (d.data()['medicationName'] as String? ?? '')
                            .trim()
                            .isNotEmpty &&
                        (d.data()['stockCount'] as num? ?? 0) <= 5)
                    .length;

                return SingleChildScrollView(
                  physics: const BouncingScrollPhysics(),
                  padding:
                      const EdgeInsets.symmetric(horizontal: 20, vertical: 16),
                  child: Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      _buildHeader(),
                      const SizedBox(height: 20),
                      if (lowStockCount > 0) ...[
                        _buildLowStockBanner(lowStockCount),
                        const SizedBox(height: 14),
                      ],
                      _buildNextMedCard(upcomingMed),
                      const SizedBox(height: 24),
                      _buildQuickActions(
                          total, compDocs.isEmpty ? 0 : compDocs.length),
                      const SizedBox(height: 24),
                      _buildProgressSection(
                          taken, missed, total, progress, lowStockCount),
                      const SizedBox(height: 24),
                      _buildRecentActivitySection(logs, schedDocs),
                      const SizedBox(height: 16),
                    ],
                  ),
                );
              },
            );
          },
        );
      },
    );
  }

  static const List<List<Color>> _avatarGradients = [
    [Color(0xFF00C882), Color(0xFF00A36C)], // Emerald Mint
    [Color(0xFF06B6D4), Color(0xFF0891B2)], // Ocean Cyan
    [Color(0xFF8B5CF6), Color(0xFF6D28D9)], // Royal Purple
    [Color(0xFFEC4899), Color(0xFFDB2777)], // Vibrant Pink
    [Color(0xFFF43F5E), Color(0xFFE11D48)], // Coral Rose
    [Color(0xFF475569), Color(0xFF1E293B)], // Midnight Slate
  ];

  String _cachedHeaderPhotoUrl = '';
  String _cachedHeaderName = '';
  int _cachedAvatarGradIdx = 0;

  Widget _buildHeader() {
    final theme = Theme.of(context);
    final primaryTextColor = theme.colorScheme.onSurface;
    final secondaryTextColor = primaryTextColor.withValues(alpha: 0.65);
    final cardBgColor = theme.cardTheme.color ?? theme.colorScheme.surface;
    final isDark = theme.brightness == Brightness.dark;

    return StreamBuilder<DocumentSnapshot<Map<String, dynamic>>>(
      stream: _userDocStream,
      builder: (context, userSnap) {
        if (userSnap.hasData && userSnap.data?.data() != null) {
          final userData = userSnap.data!.data()!;
          _cachedHeaderName = userData['name'] ?? widget.displayName;
          _cachedHeaderPhotoUrl = (userData['photoUrl'] ??
                  userData['profilePhotoUrl'] ??
                  _authPhotoUrl ??
                  '')
              .toString();
          _cachedAvatarGradIdx = (userData['avatarGradientIndex'] as int? ?? 0)
              .clamp(0, _avatarGradients.length - 1);
        }

        final name = _cachedHeaderName.isNotEmpty
            ? _cachedHeaderName
            : widget.displayName;
        final photoUrl = _cachedHeaderPhotoUrl.isNotEmpty
            ? _cachedHeaderPhotoUrl
            : (_authPhotoUrl ?? '');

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
                          fontSize: 15,
                          color: secondaryTextColor,
                          fontWeight: FontWeight.w500),
                    ),
                    const SizedBox(width: 8),
                    Container(
                      padding: const EdgeInsets.symmetric(
                          horizontal: 8, vertical: 2),
                      decoration: BoxDecoration(
                        color: const Color(0xFF00A36C).withValues(alpha: 0.12),
                        borderRadius: BorderRadius.circular(10),
                      ),
                      child: const Text(
                        'Patient',
                        style: TextStyle(
                          fontSize: 11,
                          fontWeight: FontWeight.bold,
                          color: Color(0xFF00A36C),
                        ),
                      ),
                    ),
                  ],
                ),
                const SizedBox(height: 2),
                Text(
                  name,
                  style: TextStyle(
                      fontSize: 24,
                      color: primaryTextColor,
                      fontWeight: FontWeight.bold),
                ),
              ],
            ),
            Row(
              children: [
                GestureDetector(
                  onTap: widget.onGoToAlerts,
                  child: Container(
                    width: 44,
                    height: 44,
                    decoration: BoxDecoration(
                        color: cardBgColor,
                        shape: BoxShape.circle,
                        boxShadow: [
                          BoxShadow(
                              color: Colors.black
                                  .withValues(alpha: isDark ? 0.2 : 0.04),
                              blurRadius: 10)
                        ]),
                    child: Stack(
                      alignment: Alignment.center,
                      children: [
                        Icon(LucideIcons.bell,
                            color: primaryTextColor, size: 22),
                        if (widget.unreadCount > 0)
                          Positioned(
                            top: 8,
                            right: 8,
                            child: Container(
                              width: 10,
                              height: 10,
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
                ),
                const SizedBox(width: 10),
                GestureDetector(
                  onTap: widget.onGoToProfile,
                  child: AppAvatar(
                    name: name,
                    imageUrl: photoUrl,
                    size: 44,
                    gradientIndex: _cachedAvatarGradIdx,
                    showGradientBorder: true,
                  ),
                ),
              ],
            ),
          ],
        );
      },
    );
  }

  Widget _buildLowStockBanner(int count) {
    return Container(
      padding: const EdgeInsets.symmetric(horizontal: 16, vertical: 12),
      decoration: BoxDecoration(
        color: const Color(0xFFFEF3C7),
        borderRadius: BorderRadius.circular(16),
        border: Border.all(color: const Color(0xFFFBBF24), width: 1),
      ),
      child: Row(
        children: [
          const Icon(Icons.warning_amber_rounded,
              color: Color(0xFFF59E0B), size: 20),
          const SizedBox(width: 10),
          Expanded(
            child: Text(
              'Low stock alert: $count compartment${count > 1 ? 's have' : ' has'} 5 or fewer pills remaining.',
              style: const TextStyle(
                  fontSize: 13,
                  color: Color(0xFF92400E),
                  fontWeight: FontWeight.w500),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildNextMedCard(Map<String, dynamic>? med) {
    final ts = med?['scheduledTime'] as Timestamp?;
    final isUpcoming = med != null && ts != null && ts.toDate().isAfter(_now);

    final name = isUpcoming
        ? (med['medicationName'] ?? 'Medication')
        : 'No upcoming medications';
    final dosage = isUpcoming ? (med['dosage'] ?? '') : '';
    final comp = isUpcoming ? (med['compartment'] ?? '') : '';
    final timeStr = isUpcoming ? DateFormat('hh:mm a').format(ts.toDate()) : '';

    String countdownLabel = 'All clear';
    if (isUpcoming) {
      final diff = ts.toDate().difference(_now);
      countdownLabel = _formatCountdown(diff.isNegative ? Duration.zero : diff);
    }

    return Container(
      padding: const EdgeInsets.all(22),
      decoration: BoxDecoration(
        color: const Color(0xFF00A36C),
        borderRadius: BorderRadius.circular(28),
        boxShadow: [
          BoxShadow(
              color: const Color(0xFF00A36C).withValues(alpha: 0.30),
              blurRadius: 16,
              offset: const Offset(0, 6))
        ],
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            mainAxisAlignment: MainAxisAlignment.spaceBetween,
            children: [
              const Text('NEXT MEDICATION',
                  style: TextStyle(
                      color: Colors.white,
                      fontSize: 12,
                      fontWeight: FontWeight.bold,
                      letterSpacing: 1.1)),
              Container(
                padding:
                    const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
                decoration: BoxDecoration(
                    color: Colors.white.withValues(alpha: 0.2),
                    borderRadius: BorderRadius.circular(20)),
                child: Row(
                  children: [
                    const Icon(Icons.access_time_rounded,
                        color: Colors.white, size: 14),
                    const SizedBox(width: 4),
                    Text(
                      countdownLabel,
                      style: const TextStyle(
                          color: Colors.white,
                          fontSize: 12,
                          fontWeight: FontWeight.w600),
                    ),
                  ],
                ),
              ),
            ],
          ),
          const SizedBox(height: 16),
          Row(
            children: [
              Container(
                width: 52,
                height: 52,
                decoration: BoxDecoration(
                    color: Colors.white.withValues(alpha: 0.2),
                    shape: BoxShape.circle),
                child: Icon(
                  isUpcoming ? LucideIcons.pill : LucideIcons.pill,
                  color: Colors.white,
                  size: 26,
                ),
              ),
              const SizedBox(width: 14),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Text(
                      name,
                      style: const TextStyle(
                          color: Colors.white,
                          fontSize: 20,
                          fontWeight: FontWeight.bold),
                    ),
                    if (isUpcoming &&
                        (dosage.isNotEmpty ||
                            timeStr.isNotEmpty ||
                            comp.isNotEmpty))
                      Padding(
                        padding: const EdgeInsets.only(top: 4),
                        child: Text(
                          [
                            if (dosage.isNotEmpty) dosage,
                            if (timeStr.isNotEmpty) timeStr,
                            if (comp.isNotEmpty) comp
                          ].join(' · '),
                          style: const TextStyle(
                              color: Colors.white70, fontSize: 13),
                        ),
                      )
                    else if (!isUpcoming)
                      const Padding(
                        padding: EdgeInsets.only(top: 4),
                        child: Text(
                          'No more doses scheduled for today',
                          style: TextStyle(color: Colors.white70, fontSize: 13),
                        ),
                      ),
                  ],
                ),
              ),
            ],
          ),
          // Hero CTA
          const SizedBox(height: 20),
          SizedBox(
            width: double.infinity,
            height: 50,
            child: ElevatedButton.icon(
              style: ElevatedButton.styleFrom(
                backgroundColor: Colors.white,
                foregroundColor: const Color(0xFF00A36C),
                elevation: 0,
                shape: RoundedRectangleBorder(
                  borderRadius: BorderRadius.circular(25),
                ),
              ),
              onPressed: widget.onGoToMeds,
              icon: Icon(
                widget.isCaregiver
                    ? Icons.add_circle_rounded
                    : Icons.calendar_month_rounded,
                size: 18,
              ),
              label: Text(
                widget.isCaregiver ? 'Add Medication' : 'View Schedule',
                style: const TextStyle(
                  fontSize: 14,
                  fontWeight: FontWeight.bold,
                ),
              ),
            ),
          ),
          const SizedBox(height: 10),
          SizedBox(
            width: double.infinity,
            height: 50,
            child: OutlinedButton.icon(
              style: OutlinedButton.styleFrom(
                foregroundColor: Colors.white,
                side: const BorderSide(color: Colors.white, width: 1.5),
                shape: RoundedRectangleBorder(
                  borderRadius: BorderRadius.circular(25),
                ),
              ),
              onPressed: _dispatchingEmergency ? null : _onEmergencyDispense,
              icon: _dispatchingEmergency
                  ? const SmartDoseLoading(size: 20, color: Colors.white)
                  : const Icon(Icons.emergency_rounded,
                      size: 18, color: Colors.white),
              label: Text(
                _dispatchingEmergency
                    ? 'Sending Emergency Request…'
                    : 'Emergency Dispense',
                style: const TextStyle(
                  fontSize: 14,
                  fontWeight: FontWeight.bold,
                  color: Colors.white,
                ),
              ),
            ),
          ),
        ],
      ),
    );
  }

  Widget _buildProgressSection(
      int taken, int missed, int total, double progress, int lowStock) {
    final pct = total > 0 ? '${(progress * 100).round()}%' : '—';
    final theme = Theme.of(context);
    final isDark = theme.brightness == Brightness.dark;
    final cardBgColor = theme.cardTheme.color ?? theme.colorScheme.surface;
    final primaryTextColor = theme.colorScheme.onSurface;
    final secondaryTextColor = primaryTextColor.withValues(alpha: 0.65);

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          mainAxisAlignment: MainAxisAlignment.spaceBetween,
          children: [
            Text("Today's progress",
                style: TextStyle(
                    fontSize: 18,
                    fontWeight: FontWeight.bold,
                    color: primaryTextColor)),
            GestureDetector(
              onTap: widget.onGoToHistory,
              child: const Text('Details',
                  style: TextStyle(
                      fontSize: 14,
                      fontWeight: FontWeight.w600,
                      color: Color(0xFF00A36C))),
            ),
          ],
        ),
        const SizedBox(height: 14),
        Container(
          padding: const EdgeInsets.all(20),
          decoration: BoxDecoration(
            color: cardBgColor,
            borderRadius: BorderRadius.circular(28),
            boxShadow: [
              BoxShadow(
                  color: Colors.black.withValues(alpha: isDark ? 0.2 : 0.03),
                  blurRadius: 12,
                  offset: const Offset(0, 4))
            ],
          ),
          child: Row(
            children: [
              SizedBox(
                width: 110,
                height: 110,
                child: Stack(
                  alignment: Alignment.center,
                  children: [
                    SizedBox(
                      width: 100,
                      height: 100,
                      child: CircularProgressIndicator(
                        value: progress,
                        strokeWidth: 12,
                        backgroundColor: isDark
                            ? const Color(0xFF064E3B)
                            : const Color(0xFFD1FAE5),
                        valueColor: const AlwaysStoppedAnimation<Color>(
                            Color(0xFF00A36C)),
                        strokeCap: StrokeCap.round,
                      ),
                    ),
                    Column(
                      mainAxisAlignment: MainAxisAlignment.center,
                      children: [
                        Text(pct,
                            style: TextStyle(
                                fontSize: 22,
                                fontWeight: FontWeight.bold,
                                color: primaryTextColor)),
                        Text('of today',
                            style: TextStyle(
                                fontSize: 11, color: secondaryTextColor)),
                      ],
                    ),
                  ],
                ),
              ),
              const SizedBox(width: 24),
              Expanded(
                child: Column(
                  children: [
                    _buildProgressRow(const Color(0xFF10B981), 'Pills taken',
                        '$taken of $total'),
                    const SizedBox(height: 10),
                    _buildProgressRow(
                        const Color(0xFFEF4444), 'Missed doses', '$missed'),
                    const SizedBox(height: 10),
                    _buildProgressRow(const Color(0xFFF59E0B),
                        'Low stock items', '$lowStock'),
                  ],
                ),
              ),
            ],
          ),
        ),
      ],
    );
  }

  Widget _buildProgressRow(Color dotColor, String label, String value) {
    final theme = Theme.of(context);
    final primaryTextColor = theme.colorScheme.onSurface;
    final secondaryTextColor = primaryTextColor.withValues(alpha: 0.65);

    return Row(
      children: [
        Container(
            width: 10,
            height: 10,
            decoration: BoxDecoration(color: dotColor, shape: BoxShape.circle)),
        const SizedBox(width: 8),
        Expanded(
            child: Text(label,
                style: TextStyle(fontSize: 14, color: secondaryTextColor))),
        Text(value,
            style: TextStyle(
                fontSize: 14,
                fontWeight: FontWeight.bold,
                color: primaryTextColor)),
      ],
    );
  }

  Widget _buildQuickActions(int totalDoses, int compCount) {
    final theme = Theme.of(context);
    final isDark = theme.brightness == Brightness.dark;
    final primaryTextColor = theme.colorScheme.onSurface;

    final actions = [
      {
        'icon': LucideIcons.scanEye,
        'label': 'Live Camera',
        'cb': () => Navigator.push(context,
            MaterialPageRoute(builder: (_) => const CameraFeedScreen())),
      },
      {
        'icon': LucideIcons.usersRound,
        'label': 'Emergency\nContacts',
        'cb': () => Navigator.push(
            context,
            MaterialPageRoute(
                builder: (_) => EmergencyContactsScreen(patientUid: _uid))),
      },
      {
        'icon': Icons.inventory_2_outlined,
        'label': 'Inventory',
        'cb': () {
          if (widget.onGoToInventory != null) {
            widget.onGoToInventory!();
          } else {
            widget.onGoToMeds();
          }
        },
      },
      {
        'icon': LucideIcons.qrCode,
        'label': 'My QR\nCode',
        'cb': () => Navigator.push(context,
            MaterialPageRoute(builder: (_) => const PairCaregiverScreen())),
      },
    ];

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Text('Quick actions',
            style: TextStyle(
                fontSize: 18,
                fontWeight: FontWeight.bold,
                color: primaryTextColor)),
        const SizedBox(height: 16),
        Row(
          mainAxisAlignment: MainAxisAlignment.spaceBetween,
          crossAxisAlignment: CrossAxisAlignment.start,
          children: actions.map((a) {
            return Expanded(
              child: GestureDetector(
                onTap: a['cb'] as VoidCallback,
                child: Column(
                  mainAxisSize: MainAxisSize.min,
                  crossAxisAlignment: CrossAxisAlignment.center,
                  children: [
                    Container(
                      width: 64,
                      height: 64,
                      decoration: BoxDecoration(
                        color: isDark
                            ? const Color(0xFF1E2D25)
                            : const Color(0xFFE8F8F0),
                        shape: BoxShape.circle,
                        boxShadow: [
                          BoxShadow(
                            color: const Color(0xFF00A36C)
                                .withValues(alpha: isDark ? 0.18 : 0.12),
                            blurRadius: 12,
                            offset: const Offset(0, 4),
                          ),
                        ],
                      ),
                      child: Icon(a['icon'] as IconData,
                          color: const Color(0xFF00A36C), size: 24),
                    ),
                    const SizedBox(height: 8),
                    Text(
                      a['label'] as String,
                      textAlign: TextAlign.center,
                      style: TextStyle(
                        fontSize: 12,
                        fontWeight: FontWeight.w600,
                        color: primaryTextColor,
                        height: 1.3,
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
    List<QueryDocumentSnapshot<Map<String, dynamic>>> logs,
    List<QueryDocumentSnapshot<Map<String, dynamic>>> schedDocs,
  ) {
    final theme = Theme.of(context);
    final isDark = theme.brightness == Brightness.dark;
    final cardBgColor = theme.cardTheme.color ?? theme.colorScheme.surface;
    final primaryTextColor = theme.colorScheme.onSurface;
    final secondaryTextColor = primaryTextColor.withValues(alpha: 0.65);
    final now = _now;

    // Sort logs newest-first and take up to 5
    final sortedLogs = [...logs]..sort((a, b) {
        final tsA = a.data()['timestamp'] as Timestamp?;
        final tsB = b.data()['timestamp'] as Timestamp?;
        if (tsA == null && tsB == null) return 0;
        if (tsA == null) return 1;
        if (tsB == null) return -1;
        return tsB.compareTo(tsA);
      });
    final recentLogs = sortedLogs.take(5).toList();

    // For empty state: find upcoming scheduled doses
    final upcomingSchedDocs = schedDocs.where((doc) {
      final ts = doc.data()['scheduledTime'] as Timestamp?;
      if (ts == null) return false;
      final t = ts.toDate();
      final todayTime =
          DateTime(now.year, now.month, now.day, t.hour, t.minute);
      return todayTime.isAfter(now);
    }).toList();

    return Column(
      crossAxisAlignment: CrossAxisAlignment.start,
      children: [
        Row(
          mainAxisAlignment: MainAxisAlignment.spaceBetween,
          children: [
            Text(
              'Recent Activity',
              style: TextStyle(
                fontSize: 18,
                fontWeight: FontWeight.bold,
                color: primaryTextColor,
              ),
            ),
            GestureDetector(
              onTap: widget.onGoToHistory,
              child: const Text(
                'View History',
                style: TextStyle(
                  fontSize: 14,
                  fontWeight: FontWeight.w600,
                  color: Color(0xFF00A36C),
                ),
              ),
            ),
          ],
        ),
        const SizedBox(height: 14),
        Container(
          width: double.infinity,
          decoration: BoxDecoration(
            color: cardBgColor,
            borderRadius: BorderRadius.circular(24),
            boxShadow: [
              BoxShadow(
                color: Colors.black.withValues(alpha: isDark ? 0.2 : 0.03),
                blurRadius: 12,
                offset: const Offset(0, 4),
              ),
            ],
          ),
          child: recentLogs.isNotEmpty
              ? Column(
                  children: List.generate(recentLogs.length, (i) {
                    final doc = recentLogs[i];
                    final data = doc.data();
                    final medName =
                        data['medicationName'] as String? ?? 'Medication';
                    final status = doseOutcome(data);
                    final ts = data['timestamp'] as Timestamp?;
                    final timeStr =
                        data['eventTimeKnown'] == false || ts == null
                            ? 'Time unknown'
                            : DateFormat('hh:mm a').format(ts.toDate());

                    // Determine visual treatment based on status/type
                    final bool isTaken = status == 'taken' || status == 'late';
                    final bool isMissed = status == 'missed';
                    final bool isEmergency =
                        status == 'emergency' || status == 'requested';

                    Color statusColor;
                    Color statusBg;
                    IconData iconData;
                    String statusLabel;
                    String actionLabel;

                    if (isEmergency) {
                      statusColor = const Color(0xFFDC2626);
                      statusBg = isDark
                          ? const Color(0xFF450A0A)
                          : const Color(0xFFFEF2F2);
                      iconData = Icons.emergency_rounded;
                      statusLabel = 'Emergency';
                      actionLabel = 'Emergency dispense requested';
                    } else if (isTaken) {
                      statusColor = const Color(0xFF10B981);
                      statusBg = isDark
                          ? const Color(0xFF064E3B)
                          : const Color(0xFFECFDF5);
                      iconData = Icons.check_rounded;
                      statusLabel = status == 'late' ? 'Taken Late' : 'Taken';
                      actionLabel =
                          status == 'late' ? 'Dose taken late' : 'Dose taken';
                    } else if (status == 'dispensed') {
                      statusColor = const Color(0xFF2563EB);
                      statusBg = isDark
                          ? const Color(0xFF1E3A8A)
                          : const Color(0xFFDBEAFE);
                      iconData = LucideIcons.pill;
                      statusLabel = 'Dispensed';
                      actionLabel = 'Pill dispensed; intake not confirmed';
                    } else if (status == 'partial') {
                      statusColor = const Color(0xFFD97706);
                      statusBg = isDark
                          ? const Color(0xFF78350F)
                          : const Color(0xFFFEF3C7);
                      iconData = Icons.warning_amber_rounded;
                      statusLabel = 'Partial Dispense';
                      actionLabel = 'Dispense incomplete';
                    } else if ([
                      'failed',
                      'error',
                      'out_of_stock',
                      'dispense_blocked',
                      'compartment_mismatch'
                    ].contains(status)) {
                      statusColor = const Color(0xFFDC2626);
                      statusBg = isDark
                          ? const Color(0xFF450A0A)
                          : const Color(0xFFFEF2F2);
                      iconData = Icons.warning_amber_rounded;
                      statusLabel = 'Failed';
                      actionLabel = 'Dispense failed';
                    } else {
                      statusColor = isMissed
                          ? const Color(0xFFEF4444)
                          : const Color(0xFF64748B);
                      statusBg = isDark
                          ? const Color(0xFF451A1A)
                          : const Color(0xFFFEF2F2);
                      iconData = Icons.close_rounded;
                      statusLabel = isMissed
                          ? 'Missed'
                          : status == 'skipped'
                              ? 'Skipped'
                              : 'Unknown';
                      actionLabel = isMissed
                          ? 'Dose missed'
                          : status == 'skipped'
                              ? 'Dose skipped'
                              : 'Outcome not confirmed';
                    }

                    return Column(
                      children: [
                        Padding(
                          padding: const EdgeInsets.symmetric(
                              horizontal: 16, vertical: 14),
                          child: Row(
                            children: [
                              Container(
                                width: 42,
                                height: 42,
                                decoration: BoxDecoration(
                                  color: statusBg,
                                  shape: BoxShape.circle,
                                ),
                                child: Icon(iconData,
                                    color: statusColor, size: 20),
                              ),
                              const SizedBox(width: 14),
                              Expanded(
                                child: Column(
                                  crossAxisAlignment: CrossAxisAlignment.start,
                                  children: [
                                    Text(
                                      medName,
                                      style: TextStyle(
                                        fontSize: 15,
                                        fontWeight: FontWeight.bold,
                                        color: primaryTextColor,
                                      ),
                                      maxLines: 1,
                                      overflow: TextOverflow.ellipsis,
                                    ),
                                    const SizedBox(height: 2),
                                    Text(
                                      '$actionLabel · $timeStr',
                                      style: TextStyle(
                                        fontSize: 13,
                                        color: secondaryTextColor,
                                      ),
                                    ),
                                  ],
                                ),
                              ),
                              const SizedBox(width: 8),
                              Container(
                                padding: const EdgeInsets.symmetric(
                                    horizontal: 10, vertical: 4),
                                decoration: BoxDecoration(
                                  color: statusBg,
                                  borderRadius: BorderRadius.circular(20),
                                ),
                                child: Text(
                                  statusLabel,
                                  style: TextStyle(
                                    fontSize: 12,
                                    fontWeight: FontWeight.bold,
                                    color: statusColor,
                                  ),
                                ),
                              ),
                            ],
                          ),
                        ),
                        if (i < recentLogs.length - 1)
                          Divider(
                            height: 1,
                            indent: 72,
                            endIndent: 16,
                            color: theme.dividerColor,
                          ),
                      ],
                    );
                  }),
                )
              : schedDocs.isEmpty
                  // No schedule at all
                  ? Padding(
                      padding: const EdgeInsets.all(24),
                      child: Center(
                        child: Column(
                          children: [
                            Container(
                              width: 52,
                              height: 52,
                              decoration: BoxDecoration(
                                color: isDark
                                    ? const Color(0xFF1E2D25)
                                    : const Color(0xFFE8F8F0),
                                shape: BoxShape.circle,
                              ),
                              child: const Icon(LucideIcons.pill,
                                  color: Color(0xFF00A36C), size: 24),
                            ),
                            const SizedBox(height: 14),
                            Text(
                              'No activity yet today',
                              style: TextStyle(
                                fontSize: 15,
                                fontWeight: FontWeight.bold,
                                color: primaryTextColor,
                              ),
                            ),
                            const SizedBox(height: 4),
                            Text(
                              'Add medications to start tracking doses',
                              textAlign: TextAlign.center,
                              style: TextStyle(
                                  fontSize: 13, color: secondaryTextColor),
                            ),
                          ],
                        ),
                      ),
                    )
                  // Has schedule but no logs yet — show upcoming doses
                  : Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Padding(
                          padding: const EdgeInsets.fromLTRB(16, 14, 16, 8),
                          child: Text(
                            'Upcoming today',
                            style: TextStyle(
                              fontSize: 13,
                              fontWeight: FontWeight.w600,
                              color: secondaryTextColor,
                              letterSpacing: 0.5,
                            ),
                          ),
                        ),
                        ...List.generate(
                          upcomingSchedDocs.take(3).length,
                          (i) {
                            final doc = upcomingSchedDocs[i];
                            final data = doc.data();
                            final medName = data['medicationName'] as String? ??
                                'Medication';
                            final dosage = data['dosage'] as String? ?? '';
                            final ts = data['scheduledTime'] as Timestamp?;
                            final t = ts?.toDate();
                            final timeStr = t != null
                                ? DateFormat('hh:mm a').format(DateTime(
                                    now.year,
                                    now.month,
                                    now.day,
                                    t.hour,
                                    t.minute))
                                : '';

                            return Column(
                              children: [
                                Padding(
                                  padding: const EdgeInsets.symmetric(
                                      horizontal: 16, vertical: 12),
                                  child: Row(
                                    children: [
                                      Container(
                                        width: 42,
                                        height: 42,
                                        decoration: BoxDecoration(
                                          color: isDark
                                              ? const Color(0xFF1E3A5F)
                                              : const Color(0xFFEFF6FF),
                                          shape: BoxShape.circle,
                                        ),
                                        child: const Icon(LucideIcons.clock,
                                            color: Color(0xFF3B82F6), size: 20),
                                      ),
                                      const SizedBox(width: 14),
                                      Expanded(
                                        child: Column(
                                          crossAxisAlignment:
                                              CrossAxisAlignment.start,
                                          children: [
                                            Text(
                                              medName,
                                              style: TextStyle(
                                                fontSize: 15,
                                                fontWeight: FontWeight.bold,
                                                color: primaryTextColor,
                                              ),
                                              maxLines: 1,
                                              overflow: TextOverflow.ellipsis,
                                            ),
                                            if (dosage.isNotEmpty)
                                              Text(
                                                dosage,
                                                style: TextStyle(
                                                  fontSize: 13,
                                                  color: secondaryTextColor,
                                                ),
                                              ),
                                          ],
                                        ),
                                      ),
                                      Text(
                                        timeStr,
                                        style: const TextStyle(
                                          fontSize: 13,
                                          fontWeight: FontWeight.w600,
                                          color: Color(0xFF3B82F6),
                                        ),
                                      ),
                                    ],
                                  ),
                                ),
                                if (i < upcomingSchedDocs.take(3).length - 1)
                                  Divider(
                                    height: 1,
                                    indent: 72,
                                    endIndent: 16,
                                    color: theme.dividerColor,
                                  ),
                              ],
                            );
                          },
                        ),
                        const SizedBox(height: 4),
                      ],
                    ),
        ),
      ],
    );
  }
}
