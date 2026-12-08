import 'package:smartdose/services/dose_outcome.dart';
import 'package:flutter/material.dart';
import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:firebase_auth/firebase_auth.dart';
import 'package:fl_chart/fl_chart.dart';
import 'package:intl/intl.dart';
import 'package:lucide_icons_flutter/lucide_icons.dart';
import 'alerts_tab.dart';
import 'package:smartdose/shared/widgets/smartdose_loading.dart';
import 'package:smartdose/services/medication_schedule.dart';
import 'package:smartdose/services/initial_data_stream.dart';
import 'package:smartdose/shared/widgets/dispense_evidence_image.dart';
import 'package:smartdose/services/medication_confirmation_service.dart';

class PatientHistoryTab extends StatefulWidget {
  final String? patientUid;
  final FirebaseFirestore? firestore;
  final String? Function()? currentUserUid;
  final DateTime Function()? now;
  final Duration loadTimeout;
  const PatientHistoryTab(
      {super.key,
      this.patientUid,
      this.firestore,
      this.currentUserUid,
      this.now,
      this.loadTimeout = const Duration(seconds: 12)});

  @override
  State<PatientHistoryTab> createState() => _PatientHistoryTabState();
}

class _PatientHistoryTabState extends State<PatientHistoryTab> {
  String _historyFilter = 'Week';
  Stream<QuerySnapshot<Map<String, dynamic>>>? _historyLogsStream;
  Stream<QuerySnapshot<Map<String, dynamic>>>? _schedulesStream;
  Stream<QuerySnapshot<Map<String, dynamic>>>? _weeklyLogsStream;
  final Set<String> _confirming = {};
  final Set<String> _deletingLogIds = {};
  bool _clearingHistory = false;
  String? get _actorUid => widget.currentUserUid != null
      ? widget.currentUserUid!()
      : FirebaseAuth.instance.currentUser?.uid;

  bool _isDeletableRecord(Map<String, dynamic> item) {
    final docId = item['docId'];
    return _uid != null &&
        item['isDerived'] != true &&
        docId is String &&
        docId.isNotEmpty;
  }

  bool _isIssueRecord(Map<String, dynamic> item) {
    const keptOutcomes = {
      'taken',
      'late',
      'dispensed',
      'partial',
      'emergency',
    };
    return !keptOutcomes.contains(doseOutcome(item));
  }

  Future<bool> _confirmDeleteDialog({
    required String title,
    required String message,
    String confirmLabel = 'Delete',
  }) async {
    final confirmed = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        title: Text(title),
        content: Text(message),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx, false),
            child: const Text('Cancel'),
          ),
          FilledButton(
            style: FilledButton.styleFrom(
              backgroundColor: const Color(0xFFEF4444),
            ),
            onPressed: () => Navigator.pop(ctx, true),
            child: Text(confirmLabel),
          ),
        ],
      ),
    );
    return confirmed == true;
  }

  Future<bool> _deleteLogDocs(List<String> docIds) async {
    final uid = _uid;
    if (uid == null || docIds.isEmpty) return false;
    final pending = docIds.where((id) => !_deletingLogIds.contains(id)).toList();
    if (pending.isEmpty) return false;
    if (mounted) {
      setState(() => _deletingLogIds.addAll(pending));
    } else {
      _deletingLogIds.addAll(pending);
    }
    try {
      final logsRef = _db.collection('dispensingLogs');
      if (pending.length == 1) {
        await logsRef.doc(pending.first).delete().timeout(widget.loadTimeout);
      } else {
        for (var start = 0; start < pending.length; start += 450) {
          final batch = _db.batch();
          for (final id in pending.skip(start).take(450)) {
            batch.delete(logsRef.doc(id));
          }
          await batch.commit().timeout(widget.loadTimeout);
        }
      }
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          content: Text(pending.length == 1
              ? 'History record deleted.'
              : '${pending.length} history records deleted.'),
        ));
      }
      return true;
    } on FirebaseException catch (error) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          content: Text(error.code == 'permission-denied'
              ? 'Delete permission was denied. Check your connection and Firestore rules.'
              : 'Could not delete history record. Check your connection and try again.'),
          backgroundColor: const Color(0xFFEF4444),
        ));
      }
      return false;
    } catch (_) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
          content: Text(
              'Could not delete history record. Check your connection and try again.'),
          backgroundColor: Color(0xFFEF4444),
        ));
      }
      return false;
    } finally {
      if (mounted) {
        setState(() => _deletingLogIds.removeAll(pending));
      } else {
        _deletingLogIds.removeAll(pending);
      }
    }
  }

  Future<void> _deleteSingleRecord(
    Map<String, dynamic> item, {
    BuildContext? sheetContext,
  }) async {
    if (!_isDeletableRecord(item)) return;
    final docId = item['docId'] as String;
    final name = (item['medicationName'] as String? ?? 'Medication').trim();
    final label = name.isNotEmpty ? name : 'this medication';
    final confirmed = await _confirmDeleteDialog(
      title: 'Delete history record?',
      message: 'Permanently remove the $label record from medication history?',
    );
    if (!confirmed || !mounted) return;
    final deleted = await _deleteLogDocs([docId]);
    if (deleted && sheetContext != null && sheetContext.mounted) {
      Navigator.pop(sheetContext);
    }
  }

  Future<void> _clearHistoryRecords({
    required List<String> docIds,
    required String title,
    required String message,
    required String confirmLabel,
  }) async {
    if (_clearingHistory || docIds.isEmpty) return;
    final confirmed = await _confirmDeleteDialog(
      title: title,
      message: message,
      confirmLabel: confirmLabel,
    );
    if (!confirmed || !mounted) return;
    setState(() => _clearingHistory = true);
    try {
      await _deleteLogDocs(docIds);
    } finally {
      if (mounted) setState(() => _clearingHistory = false);
    }
  }

  Future<void> _confirmTaken(
      Map<String, dynamic> item, BuildContext sheet) async {
    final id = item['docId'] as String?;
    final patient = _uid, actor = _actorUid;
    if (id == null ||
        patient == null ||
        actor != patient ||
        !_confirming.add(id)) {
      return;
    }
    try {
      final accepted = await showDialog<bool>(
          context: context,
          builder: (context) => AlertDialog(
                  title: const Text('Confirm medication taken'),
                  content: const Text(
                      'Confirm only after you have taken this medication. The drop sensor and camera record dispensing separately.'),
                  actions: [
                    TextButton(
                        onPressed: () => Navigator.pop(context, false),
                        child: const Text('Cancel')),
                    FilledButton(
                        onPressed: () => Navigator.pop(context, true),
                        child: const Text('I have taken it'))
                  ]));
      if (accepted != true ||
          !mounted ||
          _uid != patient ||
          _actorUid != actor) {
        return;
      }
      await MedicationConfirmationService(
        _db,
        serverConfirm:
            widget.firestore == null ? confirmDoseTakenViaServer : null,
      ).confirmTaken(logId: id, patientUid: patient, actorUid: actor!);
      if (!mounted || _uid != patient || _actorUid != actor) return;
      if (sheet.mounted) Navigator.pop(sheet);
      ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(content: Text('Medication marked as taken.')));
    } catch (_) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
            content: Text(
                'Could not save the confirmation. Refresh history and try again.')));
      }
    } finally {
      _confirming.remove(id);
    }
  }

  FirebaseFirestore get _db => widget.firestore ?? FirebaseFirestore.instance;
  String? get _uid =>
      widget.patientUid ??
      (widget.currentUserUid != null
          ? widget.currentUserUid!()
          : FirebaseAuth.instance.currentUser?.uid);
  DateTime get _now => widget.now?.call() ?? DateTime.now();

  @override
  void initState() {
    super.initState();
    _initStreams();
  }

  @override
  void didUpdateWidget(PatientHistoryTab oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.patientUid != widget.patientUid) _initStreams();
  }

  void _initStreams() {
    final uid = _uid;
    Stream<QuerySnapshot<Map<String, dynamic>>>? query(String collection) =>
        uid == null
            ? null
            : withInitialDataDeadline(
                _db
                    .collection(collection)
                    .where('patientUid', isEqualTo: uid)
                    .snapshots(),
                timeout: widget.loadTimeout);
    _historyLogsStream = query('dispensingLogs');
    _weeklyLogsStream = query('dispensingLogs');
    _schedulesStream = query('schedules');
  }

  Widget _dataError(String message) => Padding(
        padding: const EdgeInsets.all(20),
        child: Column(children: [
          Text(message, textAlign: TextAlign.center),
          const SizedBox(height: 12),
          FilledButton(
              onPressed: () => setState(_initStreams),
              child: const Text('Retry'))
        ]),
      );

  DateTimeRange get _dateRange {
    final now = _now;
    final today = DateTime(now.year, now.month, now.day);
    switch (_historyFilter) {
      case 'Today':
        return DateTimeRange(
            start: today, end: today.add(const Duration(days: 1)));
      case 'Month':
        return DateTimeRange(
            start: today.subtract(const Duration(days: 29)),
            end: today.add(const Duration(days: 1)));
      default: // Week
        return DateTimeRange(
            start: today.subtract(const Duration(days: 6)),
            end: today.add(const Duration(days: 1)));
    }
  }

  void _showRecordDetailSheet(Map<String, dynamic> item) {
    final name = item['medicationName'] ?? 'Medication';
    final dosage = item['dosage'] ?? '';
    final ts = item['timestamp'] as Timestamp?;
    final timeStr = item['eventTimeKnown'] == false || ts == null
        ? 'Time unknown'
        : DateFormat('hh:mm a, MMM d').format(ts.toDate());
    final status = doseOutcome(item);
    final photoUrl = item['capturedPhotoUrl'] ?? item['imageUrl'];
    final irVerified = item['irVerified'] as bool? ?? false;
    final comp = item['compartment'] ?? item['compCode'] ?? '';
    final reason = item['reason'] as String?;
    final eventType = item['type'] as String? ?? 'medication';

    final theme = Theme.of(context);
    final cardBgColor = theme.colorScheme.surface;
    final primaryTextColor = theme.colorScheme.onSurface;
    final secondaryTextColor = primaryTextColor.withValues(alpha: 0.65);

    Color statusColor;
    String statusLabel;
    switch (status) {
      case 'dispensed':
        statusColor = const Color(0xFF2563EB);
        statusLabel = 'Dispensed';
        break;
      case 'partial':
        statusColor = const Color(0xFFD97706);
        statusLabel = 'Partial Dispense';
        break;
      case 'late':
        statusColor = const Color(0xFFD97706);
        statusLabel = 'Taken Late';
        break;
      case 'missed':
        statusColor = const Color(0xFFEF4444);
        statusLabel =
            item['isDerived'] == true ? 'Unconfirmed Dose' : 'Missed Dose';
        break;
      case 'expired':
        statusColor = const Color(0xFFEA580C);
        statusLabel = 'Expired';
        break;
      case 'failed':
      case 'rejected':
      case 'error':
      case 'compartment_mismatch':
      case 'out_of_stock':
      case 'dispense_blocked':
        statusColor = const Color(0xFFDC2626);
        statusLabel = status == 'rejected'
            ? 'Dispense Rejected'
            : status == 'compartment_mismatch'
                ? 'Mismatch Error'
                : (status == 'out_of_stock'
                    ? 'Out of Stock'
                    : 'Dispense Failed');
        break;
      case 'emergency':
        statusColor = const Color(0xFFDC2626);
        statusLabel = 'Emergency Dispense';
        break;
      case 'taken':
        statusColor = const Color(0xFF059669);
        statusLabel = 'Taken';
        break;
      default:
        statusColor = const Color(0xFF6B7280);
        statusLabel = 'Unknown';
    }

    showModalBottomSheet(
      context: context,
      isScrollControlled: true,
      backgroundColor: Colors.transparent,
      builder: (ctx) => ConstrainedBox(
        constraints: BoxConstraints(
          maxHeight: MediaQuery.sizeOf(ctx).height * 0.88,
        ),
        child: Container(
          padding: const EdgeInsets.all(24),
          decoration: BoxDecoration(
            color: cardBgColor,
            borderRadius: const BorderRadius.vertical(top: Radius.circular(28)),
          ),
          child: SingleChildScrollView(
          child: Column(
            mainAxisSize: MainAxisSize.min,
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                mainAxisAlignment: MainAxisAlignment.spaceBetween,
                children: [
                  Expanded(
                    child: Text(
                      name,
                      style: TextStyle(
                          fontSize: 22,
                          fontWeight: FontWeight.bold,
                          color: primaryTextColor),
                    ),
                  ),
                  IconButton(
                    icon: Icon(Icons.close_rounded, color: secondaryTextColor),
                    onPressed: () => Navigator.pop(ctx),
                  ),
                ],
              ),
              if (dosage.isNotEmpty ||
                  timeStr.isNotEmpty ||
                  comp.isNotEmpty ||
                  eventType != 'medication') ...[
                const SizedBox(height: 4),
                Text(
                  [
                    if (eventType != 'medication') eventType.toUpperCase(),
                    if (dosage.isNotEmpty) dosage,
                    if (timeStr.isNotEmpty) timeStr,
                    if (comp.isNotEmpty) comp,
                  ].join(' · '),
                  style: TextStyle(fontSize: 14, color: secondaryTextColor),
                ),
              ],
              const SizedBox(height: 16),

              // Camera snapshot section
              Container(
                height: 200,
                width: double.infinity,
                clipBehavior: Clip.antiAlias,
                decoration: BoxDecoration(
                  color: const Color(0xFF111827),
                  borderRadius: BorderRadius.circular(20),
                ),
                child: DispenseEvidenceImage(
                    path: item['capturedPhotoPath'] as String?,
                    legacyUrl: photoUrl as String?),
              ),

              const SizedBox(height: 16),

              // Verification status card
              Container(
                padding: const EdgeInsets.all(14),
                decoration: BoxDecoration(
                  color: theme.scaffoldBackgroundColor,
                  borderRadius: BorderRadius.circular(16),
                  border: Border.all(color: theme.dividerColor),
                ),
                child: Column(
                  children: [
                    Row(
                      children: [
                        const Icon(Icons.sensors_rounded,
                            color: Color(0xFF00A36C), size: 18),
                        const SizedBox(width: 10),
                        Expanded(
                          child: Text(
                            'IR Sensor – Pill Removal Detected',
                            style: TextStyle(
                                fontSize: 13,
                                fontWeight: FontWeight.w600,
                                color: primaryTextColor),
                          ),
                        ),
                        Icon(
                          irVerified
                              ? Icons.check_circle_rounded
                              : Icons.radio_button_unchecked_rounded,
                          color: irVerified
                              ? const Color(0xFF059669)
                              : secondaryTextColor,
                          size: 18,
                        ),
                      ],
                    ),
                    const SizedBox(height: 10),
                    Row(
                      children: [
                        const Icon(Icons.camera_alt_outlined,
                            color: Color(0xFF00A36C), size: 18),
                        const SizedBox(width: 10),
                        Expanded(
                          child: Text(
                            'Raspberry Pi Camera – Chute Snapshot',
                            style: TextStyle(
                                fontSize: 13,
                                fontWeight: FontWeight.w600,
                                color: primaryTextColor),
                          ),
                        ),
                        Icon(
                          DispenseEvidenceImage.hasPhoto(item)
                              ? Icons.check_circle_rounded
                              : Icons.radio_button_unchecked_rounded,
                          color: DispenseEvidenceImage.hasPhoto(item)
                              ? const Color(0xFF059669)
                              : secondaryTextColor,
                          size: 18,
                        ),
                      ],
                    ),
                    const SizedBox(height: 10),
                    Row(
                      children: [
                        const Icon(Icons.verified_rounded,
                            size: 18, color: Color(0xFF00A36C)),
                        const SizedBox(width: 10),
                        Expanded(
                          child: Text('Intake Status',
                              style: TextStyle(
                                  fontSize: 13,
                                  fontWeight: FontWeight.w600,
                                  color: primaryTextColor)),
                        ),
                        Container(
                          padding: const EdgeInsets.symmetric(
                              horizontal: 10, vertical: 4),
                          decoration: BoxDecoration(
                            color: statusColor.withValues(alpha: 0.1),
                            borderRadius: BorderRadius.circular(10),
                          ),
                          child: Text(
                            statusLabel,
                            style: TextStyle(
                                fontSize: 12,
                                fontWeight: FontWeight.bold,
                                color: statusColor),
                          ),
                        ),
                      ],
                    ),
                    if (reason != null && reason.isNotEmpty) ...[
                      const SizedBox(height: 10),
                      Row(
                        crossAxisAlignment: CrossAxisAlignment.start,
                        children: [
                          const Icon(Icons.info_outline_rounded,
                              size: 18, color: Color(0xFFEF4444)),
                          const SizedBox(width: 10),
                          Expanded(
                            child: Text(
                              reason,
                              style: const TextStyle(
                                  fontSize: 12,
                                  color: Color(0xFFEF4444),
                                  fontWeight: FontWeight.w600),
                            ),
                          ),
                        ],
                      ),
                    ],
                  ],
                ),
              ),

              if (status == 'dispensed' &&
                  _actorUid == _uid &&
                  item['docId'] != null) ...[
                const SizedBox(height: 20),
                SizedBox(
                  width: double.infinity,
                  height: 48,
                  child: ElevatedButton.icon(
                    style: ElevatedButton.styleFrom(
                      backgroundColor: const Color(0xFF00A36C),
                      foregroundColor: Colors.white,
                      shape: RoundedRectangleBorder(
                          borderRadius: BorderRadius.circular(24)),
                      elevation: 0,
                    ),
                    onPressed: () => _confirmTaken(item, ctx),
                    icon: const Icon(Icons.check_circle_outline, size: 20),
                    label: const Text('Mark as Taken',
                        style: TextStyle(
                            fontSize: 15, fontWeight: FontWeight.bold)),
                  ),
                ),
                const SizedBox(height: 12),
                SizedBox(
                  width: double.infinity,
                  height: 48,
                  child: OutlinedButton(
                    style: OutlinedButton.styleFrom(
                      foregroundColor: primaryTextColor,
                      side: BorderSide(
                          color: theme.dividerColor.withValues(alpha: 0.8)),
                      shape: RoundedRectangleBorder(
                          borderRadius: BorderRadius.circular(24)),
                    ),
                    onPressed: () => Navigator.pop(ctx),
                    child: const Text('Close',
                        style: TextStyle(
                            fontSize: 15, fontWeight: FontWeight.w600)),
                  ),
                ),
              ] else ...[
                if (status == 'dispensed' &&
                    _actorUid != _uid &&
                    item['docId'] != null) ...[
                  const SizedBox(height: 14),
                  Text(
                    'Waiting for the patient to tap Mark as Taken in their SmartDose app.',
                    style: TextStyle(
                        fontSize: 12,
                        fontWeight: FontWeight.w500,
                        color: secondaryTextColor),
                  ),
                ],
                const SizedBox(height: 20),
                SizedBox(
                  width: double.infinity,
                  height: 48,
                  child: ElevatedButton(
                    style: ElevatedButton.styleFrom(
                      backgroundColor: const Color(0xFF00A36C),
                      shape: RoundedRectangleBorder(
                          borderRadius: BorderRadius.circular(24)),
                      elevation: 0,
                    ),
                    onPressed: () => Navigator.pop(ctx),
                    child: const Text('Close',
                        style: TextStyle(
                            fontSize: 15,
                            fontWeight: FontWeight.bold,
                            color: Colors.white)),
                  ),
                ),
              ],
              if (_isDeletableRecord(item)) ...[
                const SizedBox(height: 12),
                SizedBox(
                  width: double.infinity,
                  height: 46,
                  child: OutlinedButton.icon(
                    style: OutlinedButton.styleFrom(
                      foregroundColor: const Color(0xFFEF4444),
                      side: BorderSide(
                          color: const Color(0xFFEF4444)
                              .withValues(alpha: 0.45)),
                      shape: RoundedRectangleBorder(
                          borderRadius: BorderRadius.circular(24)),
                    ),
                    onPressed: _deletingLogIds.contains(item['docId'])
                        ? null
                        : () => _deleteSingleRecord(item, sheetContext: ctx),
                    icon: const Icon(Icons.delete_outline_rounded, size: 19),
                    label: const Text('Delete record',
                        style: TextStyle(
                            fontSize: 14, fontWeight: FontWeight.w600)),
                  ),
                ),
              ],
            ],
          ),
        ),
      ),
      ),
    );
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final primaryTextColor = theme.colorScheme.onSurface;
    final secondaryTextColor = primaryTextColor.withValues(alpha: 0.65);

    return SingleChildScrollView(
      physics: const BouncingScrollPhysics(),
      padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 16),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            mainAxisAlignment: MainAxisAlignment.spaceBetween,
            children: [
              Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    'History',
                    style: TextStyle(
                        fontSize: 28,
                        fontWeight: FontWeight.w900,
                        color: primaryTextColor,
                        letterSpacing: -0.5),
                  ),
                  const SizedBox(height: 4),
                  Text(
                    'Adherence & dispensing records',
                    style: TextStyle(fontSize: 15, color: secondaryTextColor),
                  ),
                ],
              ),
              GestureDetector(
                onTap: () {
                  Navigator.push(
                    context,
                    MaterialPageRoute(builder: (_) => const PatientAlertsTab()),
                  );
                },
                child: Container(
                  width: 44,
                  height: 44,
                  decoration: BoxDecoration(
                    color: theme.cardTheme.color ?? theme.colorScheme.surface,
                    shape: BoxShape.circle,
                    boxShadow: [
                      BoxShadow(
                        color: Colors.black.withValues(
                            alpha: theme.brightness == Brightness.dark
                                ? 0.2
                                : 0.04),
                        blurRadius: 10,
                      ),
                    ],
                  ),
                  child:
                      Icon(LucideIcons.bell, color: primaryTextColor, size: 20),
                ),
              ),
            ],
          ),
          const SizedBox(height: 20),
          _buildWeeklyChartCard(),
          const SizedBox(height: 20),
          _buildPeriodFilterBar(),
          const SizedBox(height: 24),
          _buildLogsList(),
        ],
      ),
    );
  }

  Widget _buildWeeklyChartCard() {
    final theme = Theme.of(context);
    final isDark = theme.brightness == Brightness.dark;
    final cardBgColor = theme.cardTheme.color ?? theme.colorScheme.surface;
    final primaryTextColor = theme.colorScheme.onSurface;
    final secondaryTextColor = primaryTextColor.withValues(alpha: 0.65);

    return StreamBuilder<QuerySnapshot<Map<String, dynamic>>>(
      stream: _weeklyLogsStream,
      builder: (context, snapshot) {
        if (snapshot.hasError) {
          return _dataError('Could not load intake records.');
        }
        if (!snapshot.hasData &&
            snapshot.connectionState == ConnectionState.waiting) {
          return const Padding(
              padding: EdgeInsets.all(24), child: SmartDoseLoading(size: 80));
        }
        final docs = snapshot.data?.docs ?? [];

        // Build per-day counts for last 7 days
        final now = _now;
        final today = DateTime(now.year, now.month, now.day);
        final Map<int, int> takenPerDay = {}; // dayOffset (0=6d ago, 6=today)
        final Map<int, int> pendingPerDay = {};
        final Map<int, int> missedPerDay = {};
        final Map<int, int> scheduledPerDay = {};
        for (int i = 0; i < 7; i++) {
          takenPerDay[i] = 0;
          pendingPerDay[i] = 0;
          missedPerDay[i] = 0;
          scheduledPerDay[i] = 0;
        }

        for (final doc in docs) {
          final data = doc.data();
          if (data['eventTimeKnown'] == false) continue;
          final ts =
              (data['timestamp'] ?? data['createdAt']) as Timestamp?;
          if (ts == null) continue;
          final date = ts.toDate();
          final dayDate = DateTime(date.year, date.month, date.day);
          final diff = today.difference(dayDate).inDays;
          if (diff < 0 || diff > 6) continue;
          final dayIdx = 6 - diff;
          if (isRecordedIntake(data)) {
            takenPerDay[dayIdx] = (takenPerDay[dayIdx] ?? 0) + 1;
          } else if (doseOutcome(data) == 'dispensed') {
            pendingPerDay[dayIdx] = (pendingPerDay[dayIdx] ?? 0) + 1;
          } else {
            missedPerDay[dayIdx] = (missedPerDay[dayIdx] ?? 0) + 1;
          }
          scheduledPerDay[dayIdx] = (scheduledPerDay[dayIdx] ?? 0) + 1;
        }

        // Compute weekly adherence %
        final totalTaken = takenPerDay.values.fold(0, (a, b) => a + b);
        final totalPending = pendingPerDay.values.fold(0, (a, b) => a + b);
        final totalMissed = missedPerDay.values.fold(0, (a, b) => a + b);
        final totalScheduled = scheduledPerDay.values.fold(0, (a, b) => a + b);
        final adherenceText = totalScheduled == 0
            ? '—'
            : '${(totalTaken / totalScheduled * 100).round()}%';

        return Container(
          padding: const EdgeInsets.all(22),
          decoration: BoxDecoration(
            color: cardBgColor,
            borderRadius: BorderRadius.circular(32),
            boxShadow: [
              BoxShadow(
                  color: Colors.black.withValues(alpha: isDark ? 0.2 : 0.04),
                  blurRadius: 16,
                  offset: const Offset(0, 4))
            ],
          ),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                mainAxisAlignment: MainAxisAlignment.spaceBetween,
                children: [
                  Column(
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      Text(
                        adherenceText,
                        style: TextStyle(
                            fontSize: 34,
                            fontWeight: FontWeight.w900,
                            color: primaryTextColor,
                            letterSpacing: -1),
                      ),
                      const SizedBox(height: 2),
                      Text('Weekly intake records',
                          style: TextStyle(
                              fontSize: 14,
                              fontWeight: FontWeight.w500,
                              color: secondaryTextColor)),
                    ],
                  ),
                  Container(
                    padding:
                        const EdgeInsets.symmetric(horizontal: 14, vertical: 8),
                    decoration: BoxDecoration(
                      color: isDark
                          ? const Color(0xFF064E3B)
                          : const Color(0xFFDCFCE7),
                      borderRadius: BorderRadius.circular(24),
                    ),
                    child: Text(
                      '$totalScheduled dose records',
                      style: const TextStyle(
                          fontSize: 13,
                          fontWeight: FontWeight.bold,
                          color: Color(0xFF00A36C)),
                    ),
                  ),
                ],
              ),
              if (totalScheduled > 0) ...[
                const SizedBox(height: 12),
                Wrap(
                  spacing: 14,
                  runSpacing: 6,
                  children: [
                    _buildChartLegendItem(
                        const Color(0xFF00A36C),
                        '$totalTaken taken',
                        secondaryTextColor),
                    _buildChartLegendItem(
                        const Color(0xFF3B82F6),
                        '$totalPending awaiting',
                        secondaryTextColor),
                    _buildChartLegendItem(
                        const Color(0xFFEF4444),
                        '$totalMissed missed/other',
                        secondaryTextColor),
                  ],
                ),
              ],
              const SizedBox(height: 16),
              SizedBox(
                height: 125,
                child: BarChart(
                  BarChartData(
                    alignment: BarChartAlignment.spaceAround,
                    maxY: 100,
                    barTouchData: BarTouchData(
                      touchTooltipData: BarTouchTooltipData(
                        tooltipBgColor: cardBgColor,
                        getTooltipItem: (group, groupIndex, rod, rodIndex) {
                          final idx = group.x.toInt();
                          final dayTaken = takenPerDay[idx] ?? 0;
                          final dayTotal = scheduledPerDay[idx] ?? 0;
                          final dayPct = dayTotal == 0
                              ? 0
                              : (dayTaken / dayTotal * 100).round();
                          final label = dayTotal == 0
                              ? 'No records'
                              : '$dayTaken/$dayTotal taken ($dayPct%)';
                          return BarTooltipItem(
                            label,
                            TextStyle(
                                color: primaryTextColor,
                                fontSize: 12,
                                fontWeight: FontWeight.bold),
                          );
                        },
                      ),
                    ),
                    titlesData: FlTitlesData(
                      show: true,
                      topTitles: const AxisTitles(
                          sideTitles: SideTitles(showTitles: false)),
                      rightTitles: const AxisTitles(
                          sideTitles: SideTitles(showTitles: false)),
                      leftTitles: const AxisTitles(
                          sideTitles: SideTitles(showTitles: false)),
                      bottomTitles: AxisTitles(
                        sideTitles: SideTitles(
                          showTitles: true,
                          reservedSize: 28,
                          getTitlesWidget: (val, meta) {
                            final date =
                                today.subtract(Duration(days: 6 - val.toInt()));
                            final dayStr = DateFormat('EEE').format(date);
                            final twoLetter = dayStr.substring(0, 2);
                            return Padding(
                              padding: const EdgeInsets.only(top: 6.0),
                              child: Text(
                                twoLetter,
                                style: TextStyle(
                                    fontSize: 12,
                                    fontWeight: FontWeight.w700,
                                    color: secondaryTextColor),
                              ),
                            );
                          },
                        ),
                      ),
                    ),
                    gridData: const FlGridData(show: false),
                    borderData: FlBorderData(show: false),
                    barGroups: List.generate(7, (i) {
                      return _makeBarGroup(
                        i,
                        taken: takenPerDay[i] ?? 0,
                        pending: pendingPerDay[i] ?? 0,
                        missed: missedPerDay[i] ?? 0,
                        total: scheduledPerDay[i] ?? 0,
                        isDark: isDark,
                      );
                    }),
                  ),
                ),
              ),
            ],
          ),
        );
      },
    );
  }

  Widget _buildChartLegendItem(Color color, String label, Color textColor) {
    return Row(
      mainAxisSize: MainAxisSize.min,
      children: [
        Container(
          width: 8,
          height: 8,
          decoration: BoxDecoration(color: color, shape: BoxShape.circle),
        ),
        const SizedBox(width: 6),
        Text(
          label,
          style: TextStyle(
              fontSize: 12, fontWeight: FontWeight.w600, color: textColor),
        ),
      ],
    );
  }

  BarChartGroupData _makeBarGroup(
    int x, {
    required int taken,
    required int pending,
    required int missed,
    required int total,
    required bool isDark,
  }) {
    final stackItems = <BarChartRodStackItem>[];
    double cursor = 0;
    if (total > 0) {
      final takenEnd = (taken / total * 100).clamp(0.0, 100.0);
      if (takenEnd > cursor) {
        stackItems.add(BarChartRodStackItem(
            cursor, takenEnd, const Color(0xFF00A36C)));
        cursor = takenEnd;
      }
      final pendingEnd = ((taken + pending) / total * 100).clamp(0.0, 100.0);
      if (pendingEnd > cursor) {
        stackItems.add(BarChartRodStackItem(
            cursor, pendingEnd, const Color(0xFF3B82F6)));
        cursor = pendingEnd;
      }
      if (missed > 0 && 100.0 > cursor) {
        stackItems.add(BarChartRodStackItem(
            cursor, 100.0, const Color(0xFFEF4444).withValues(alpha: 0.8)));
        cursor = 100.0;
      }
    }
    return BarChartGroupData(
      x: x,
      barRods: [
        BarChartRodData(
          toY: total > 0 ? 100.0 : 0.0,
          rodStackItems: stackItems,
          color: const Color(0xFF00A36C),
          width: 28,
          borderRadius: BorderRadius.circular(24),
          backDrawRodData: BackgroundBarChartRodData(
            show: true,
            toY: 100,
            color: isDark ? const Color(0xFF1E293B) : const Color(0xFFF1F5F9),
          ),
        ),
      ],
    );
  }

  Widget _buildPeriodFilterBar() {
    final theme = Theme.of(context);
    final cardBgColor = theme.cardTheme.color ?? theme.colorScheme.surface;
    final primaryTextColor = theme.colorScheme.onSurface;
    final secondaryTextColor = primaryTextColor.withValues(alpha: 0.65);

    final filters = ['Today', 'Week', 'Month'];
    final selectedIndex = filters.indexOf(_historyFilter).clamp(0, 2);
    final alignmentX = -1.0 + (selectedIndex * 1.0);

    return Container(
      height: 52,
      padding: const EdgeInsets.all(4),
      decoration: BoxDecoration(
        color: cardBgColor,
        borderRadius: BorderRadius.circular(30),
        boxShadow: [
          BoxShadow(
            color: Colors.black.withValues(
                alpha: theme.brightness == Brightness.dark ? 0.2 : 0.03),
            blurRadius: 10,
          ),
        ],
      ),
      child: Stack(
        children: [
          // Sliding Green Pill Background Indicator
          AnimatedAlign(
            duration: const Duration(milliseconds: 300),
            curve: Curves.fastOutSlowIn,
            alignment: Alignment(alignmentX, 0.0),
            child: FractionallySizedBox(
              widthFactor: 1 / 3,
              heightFactor: 1.0,
              child: Container(
                decoration: BoxDecoration(
                  gradient: const LinearGradient(
                    begin: Alignment.centerLeft,
                    end: Alignment.centerRight,
                    colors: [Color(0xFF00C882), Color(0xFF00A36C)],
                  ),
                  borderRadius: BorderRadius.circular(26),
                  boxShadow: [
                    BoxShadow(
                      color: const Color(0xFF00A36C).withValues(alpha: 0.35),
                      blurRadius: 8,
                      offset: const Offset(0, 2),
                    ),
                  ],
                ),
              ),
            ),
          ),

          // Tab Options Row with smooth text color transition
          Row(
            children: filters.map((filter) {
              final isSelected = _historyFilter == filter;
              return Expanded(
                child: GestureDetector(
                  behavior: HitTestBehavior.opaque,
                  onTap: () => setState(() => _historyFilter = filter),
                  child: Center(
                    child: AnimatedDefaultTextStyle(
                      duration: const Duration(milliseconds: 250),
                      style: TextStyle(
                        fontSize: 14,
                        fontWeight: FontWeight.bold,
                        fontFamily: theme.textTheme.bodyMedium?.fontFamily,
                        color: isSelected ? Colors.white : secondaryTextColor,
                      ),
                      child: Text(filter),
                    ),
                  ),
                ),
              );
            }).toList(),
          ),
        ],
      ),
    );
  }

  Widget _buildLogsList() {
    final theme = Theme.of(context);
    final cardBgColor = theme.cardTheme.color ?? theme.colorScheme.surface;
    final primaryTextColor = theme.colorScheme.onSurface;
    final secondaryTextColor = primaryTextColor.withValues(alpha: 0.65);

    return StreamBuilder<QuerySnapshot<Map<String, dynamic>>>(
      stream: _historyLogsStream,
      builder: (context, logsSnapshot) {
        if (logsSnapshot.hasError) {
          return _dataError('Could not load medication history.');
        }
        if (!logsSnapshot.hasData &&
            logsSnapshot.connectionState == ConnectionState.waiting) {
          return const Center(
            child: Padding(
              padding: EdgeInsets.all(32),
              child: SmartDoseLoading(size: 140),
            ),
          );
        }

        return StreamBuilder<QuerySnapshot<Map<String, dynamic>>>(
          stream: _schedulesStream,
          builder: (context, schedSnapshot) {
            if (schedSnapshot.hasError) {
              return _dataError('Could not load medication schedules.');
            }
            if (!schedSnapshot.hasData &&
                schedSnapshot.connectionState == ConnectionState.waiting) {
              return const SmartDoseLoading(size: 80);
            }
            final range = _dateRange;
            final now = _now;
            final today = DateTime(now.year, now.month, now.day);
            final yesterday = today.subtract(const Duration(days: 1));

            final List<Map<String, dynamic>> allEvents = [];
            final Set<String> seenEventKeys = {};

            // 1. Ingest all persisted dispensingLogs within date range
            final logDocs = logsSnapshot.data?.docs ?? [];
            for (final doc in logDocs) {
              final data = doc.data();
              final ts = data['timestamp'] as Timestamp?;
              if (ts == null && data['eventTimeKnown'] == false) {
                allEvents.add({...data, 'docId': doc.id});
                seenEventKeys.add(doc.id);
                continue;
              }
              if (ts == null) continue;
              final date = ts.toDate();
              if ((date.isAfter(
                          range.start.subtract(const Duration(seconds: 1))) ||
                      date.isAtSameMomentAs(range.start)) &&
                  date.isBefore(range.end)) {
                final docId = doc.id;
                final eventMap = {...data, 'docId': docId};
                allEvents.add(eventMap);
                seenEventKeys.add(docId);
              }
            }

            // 2. Derive missed/expired scheduled doses if not already in dispensingLogs
            final schedDocs = schedSnapshot.data?.docs ?? [];
            final effectiveEnd = range.end.isBefore(now) ? range.end : now;

            for (final schedDoc in schedDocs) {
              final schedData = schedDoc.data();
              final rawTime = schedData['scheduledTime'] as Timestamp?;
              if (rawTime == null) continue;
              final medName =
                  (schedData['medicationName'] as String? ?? '').trim();
              final comp =
                  schedData['compartment'] ?? schedData['compCode'] ?? '';

              // Check days in range up to today
              int daysCount = effectiveEnd.difference(range.start).inDays + 1;
              for (int d = 0; d < daysCount; d++) {
                final dayCursor = range.start.add(Duration(days: d));
                final scheduledDoseTime =
                    scheduledDoseForDay(schedData, dayCursor);
                if (scheduledDoseTime == null) continue;

                // Dose must be in the past by at least 30 minutes to be marked as missed
                if (scheduledDoseTime
                        .isBefore(now.subtract(const Duration(minutes: 30))) &&
                    (scheduledDoseTime.isAfter(
                            range.start.subtract(const Duration(seconds: 1))) ||
                        scheduledDoseTime.isAtSameMomentAs(range.start)) &&
                    scheduledDoseTime.isBefore(range.end)) {
                  // Check if there is an existing log for this medication around this time
                  final hasMatchingLog = allEvents.any((ev) {
                    if (ev['eventTimeKnown'] == false) return false;
                    final evTs = ev['timestamp'] as Timestamp?;
                    if (evTs == null) return false;
                    final evDate = evTs.toDate();
                    final sameMed = (ev['medicationName'] as String? ?? '')
                            .trim()
                            .toLowerCase() ==
                        medName.toLowerCase();
                    final diffMin =
                        evDate.difference(scheduledDoseTime).inMinutes.abs();
                    return sameMed && diffMin <= 60;
                  });

                  if (!hasMatchingLog) {
                    final derivedId =
                        'derived_missed_${schedDoc.id}_${scheduledDoseTime.year}_${scheduledDoseTime.month}_${scheduledDoseTime.day}';
                    if (!seenEventKeys.contains(derivedId)) {
                      seenEventKeys.add(derivedId);
                      allEvents.add({
                        'docId': derivedId,
                        'medicationName': medName,
                        'dosage': schedData['dosage'] ?? '',
                        'compartment': comp,
                        'status': 'missed',
                        'type': 'missed_dose',
                        'reason':
                            'Scheduled dose time passed with no confirmed intake or dispensing',
                        'timestamp': Timestamp.fromDate(scheduledDoseTime),
                        'isDerived': true,
                      });
                    }
                  }
                }
              }
            }

            // Sort newest first
            allEvents.sort((a, b) {
              final tsA = a['timestamp'] as Timestamp?;
              final tsB = b['timestamp'] as Timestamp?;
              if (tsA == null || tsB == null) return 0;
              return tsB.compareTo(tsA);
            });

            if (allEvents.isEmpty) {
              return Container(
                width: double.infinity,
                padding: const EdgeInsets.all(32),
                decoration: BoxDecoration(
                  color: cardBgColor,
                  borderRadius: BorderRadius.circular(24),
                ),
                child: Column(
                  children: [
                    Icon(Icons.history_rounded,
                        size: 48,
                        color: secondaryTextColor.withValues(alpha: 0.4)),
                    const SizedBox(height: 16),
                    Text('No records found',
                        style: TextStyle(
                            fontSize: 18,
                            fontWeight: FontWeight.bold,
                            color: primaryTextColor)),
                    const SizedBox(height: 8),
                    Text(
                      'No medication events recorded for this period yet.',
                      textAlign: TextAlign.center,
                      style: TextStyle(fontSize: 14, color: secondaryTextColor),
                    ),
                  ],
                ),
              );
            }

            // Group events by day label
            final Map<String, List<Map<String, dynamic>>> grouped = {};
            for (final ev in allEvents) {
              if (ev['eventTimeKnown'] == false) {
                grouped
                    .putIfAbsent('Time unknown', () => <Map<String, dynamic>>[])
                    .add(ev);
                continue;
              }
              final ts = ev['timestamp'] as Timestamp?;
              if (ts == null) continue;
              final date = ts.toDate();
              final dayDate = DateTime(date.year, date.month, date.day);

              String label;
              if (dayDate == today) {
                label = 'Today';
              } else if (dayDate == yesterday) {
                label = 'Yesterday';
              } else {
                label = DateFormat('EEEE, MMM d').format(dayDate);
              }

              grouped
                  .putIfAbsent(label, () => <Map<String, dynamic>>[])
                  .add(ev);
            }

            final deletableDocIds = allEvents
                .where(_isDeletableRecord)
                .map((ev) => ev['docId'] as String)
                .toList();
            final issueDocIds = allEvents
                .where((ev) => _isDeletableRecord(ev) && _isIssueRecord(ev))
                .map((ev) => ev['docId'] as String)
                .toList();

            return Column(
              crossAxisAlignment: CrossAxisAlignment.stretch,
              children: [
                if (deletableDocIds.isNotEmpty)
                  Padding(
                    padding: const EdgeInsets.only(bottom: 10),
                    child: Row(
                      mainAxisAlignment: MainAxisAlignment.spaceBetween,
                      children: [
                        Text(
                          '${allEvents.length} record${allEvents.length == 1 ? '' : 's'}',
                          style: TextStyle(
                            fontSize: 13,
                            fontWeight: FontWeight.w600,
                            color: secondaryTextColor,
                          ),
                        ),
                        PopupMenuButton<String>(
                          enabled: !_clearingHistory,
                          tooltip: 'Clear history',
                          onSelected: (value) {
                            if (value == 'clear_issues') {
                              _clearHistoryRecords(
                                docIds: issueDocIds,
                                title: 'Clear missed & unknown records?',
                                message:
                                    'Remove ${issueDocIds.length} missed, failed, or unknown record${issueDocIds.length == 1 ? '' : 's'} from $_historyFilter?',
                                confirmLabel: 'Clear records',
                              );
                            } else if (value == 'clear_all') {
                              _clearHistoryRecords(
                                docIds: deletableDocIds,
                                title: 'Clear history for $_historyFilter?',
                                message:
                                    'Permanently delete all ${deletableDocIds.length} saved history record${deletableDocIds.length == 1 ? '' : 's'} in $_historyFilter?',
                                confirmLabel: 'Clear all',
                              );
                            }
                          },
                          itemBuilder: (context) => [
                            PopupMenuItem<String>(
                              value: 'clear_issues',
                              enabled: issueDocIds.isNotEmpty,
                              child: Row(
                                children: [
                                  const Icon(Icons.cleaning_services_outlined,
                                      size: 16),
                                  const SizedBox(width: 8),
                                  Flexible(
                                    child: Text(
                                      'Clear issues (${issueDocIds.length})',
                                      overflow: TextOverflow.ellipsis,
                                    ),
                                  ),
                                ],
                              ),
                            ),
                            PopupMenuItem<String>(
                              value: 'clear_all',
                              enabled: deletableDocIds.isNotEmpty,
                              child: Row(
                                children: [
                                  const Icon(Icons.delete_sweep_outlined,
                                      size: 16, color: Color(0xFFEF4444)),
                                  const SizedBox(width: 8),
                                  Flexible(
                                    child: Text(
                                      'Clear all in $_historyFilter (${deletableDocIds.length})',
                                      overflow: TextOverflow.ellipsis,
                                      style: const TextStyle(
                                          color: Color(0xFFEF4444)),
                                    ),
                                  ),
                                ],
                              ),
                            ),
                          ],
                          child: Container(
                            padding: const EdgeInsets.symmetric(
                                horizontal: 10, vertical: 6),
                            decoration: BoxDecoration(
                              color: const Color(0xFFEF4444)
                                  .withValues(alpha: 0.1),
                              borderRadius: BorderRadius.circular(12),
                            ),
                            child: const Row(
                              mainAxisSize: MainAxisSize.min,
                              children: [
                                Icon(Icons.delete_sweep_outlined,
                                    size: 15, color: Color(0xFFEF4444)),
                                SizedBox(width: 4),
                                Text(
                                  'Clear',
                                  style: TextStyle(
                                    fontSize: 13,
                                    fontWeight: FontWeight.bold,
                                    color: Color(0xFFEF4444),
                                  ),
                                ),
                              ],
                            ),
                          ),
                        ),
                      ],
                    ),
                  ),
                ...grouped.entries.map((entry) {
                  return Column(
                    crossAxisAlignment: CrossAxisAlignment.stretch,
                    children: [
                      Padding(
                        padding: const EdgeInsets.only(bottom: 12, top: 4),
                        child: Text(
                          entry.key,
                          style: TextStyle(
                              fontSize: 18,
                              fontWeight: FontWeight.bold,
                              color: primaryTextColor),
                        ),
                      ),
                      ...entry.value.map((item) => _buildHistoryCard(item)),
                      const SizedBox(height: 8),
                    ],
                  );
                }),
              ],
            );
          },
        );
      },
    );
  }

  Widget _buildHistoryCard(Map<String, dynamic> item) {
    final name = item['medicationName'] ?? 'Medication';
    final dosage = item['dosage'] ?? '';
    final status = doseOutcome(item);
    final ts = item['timestamp'] as Timestamp?;
    final timeStr = item['eventTimeKnown'] == false || ts == null
        ? 'Time unknown'
        : DateFormat('hh:mm a').format(ts.toDate());
    final hasPhoto = DispenseEvidenceImage.hasPhoto(item);
    final comp = item['compartment'] ?? item['compCode'] ?? '';

    final theme = Theme.of(context);
    final isDark = theme.brightness == Brightness.dark;
    final cardBgColor = theme.cardTheme.color ?? theme.colorScheme.surface;
    final primaryTextColor = theme.colorScheme.onSurface;
    final secondaryTextColor = primaryTextColor.withValues(alpha: 0.65);

    Color bg;
    Color textCol;
    IconData icon;
    String displayStatus;

    switch (status) {
      case 'dispensed':
        bg = isDark
            ? const Color(0xFF1E3A8A).withValues(alpha: 0.4)
            : const Color(0xFFDBEAFE);
        textCol = const Color(0xFF2563EB);
        icon = LucideIcons.pill;
        displayStatus = 'Dispensed';
        break;
      case 'partial':
        bg = isDark ? const Color(0xFF78350F) : const Color(0xFFFEF3C7);
        textCol = const Color(0xFFD97706);
        icon = Icons.warning_amber_rounded;
        displayStatus = 'Partial Dispense';
        break;
      case 'late':
        bg = isDark ? const Color(0xFF78350F) : const Color(0xFFFEF3C7);
        textCol = const Color(0xFFF59E0B);
        icon = Icons.access_time_rounded;
        displayStatus = 'Taken Late';
        break;
      case 'missed':
        bg = isDark ? const Color(0xFF7F1D1D) : const Color(0xFFFEE2E2);
        textCol = const Color(0xFFEF4444);
        icon = Icons.cancel_outlined;
        displayStatus = item['isDerived'] == true ? 'Unconfirmed' : 'Missed';
        break;
      case 'expired':
        bg = isDark ? const Color(0xFF7C2D12) : const Color(0xFFFFEDD5);
        textCol = const Color(0xFFEA580C);
        icon = Icons.history_toggle_off_rounded;
        displayStatus = 'Expired';
        break;
      case 'failed':
      case 'rejected':
      case 'error':
      case 'compartment_mismatch':
      case 'out_of_stock':
      case 'dispense_blocked':
        bg = isDark ? const Color(0xFF7F1D1D) : const Color(0xFFFEE2E2);
        textCol = const Color(0xFFDC2626);
        icon = Icons.warning_amber_rounded;
        displayStatus = status == 'rejected'
            ? 'Rejected'
            : status == 'compartment_mismatch'
                ? 'Mismatch'
                : (status == 'out_of_stock' ? 'Out of Stock' : 'Failed');
        break;
      case 'emergency':
        bg = isDark ? const Color(0xFF7F1D1D) : const Color(0xFFFEE2E2);
        textCol = const Color(0xFFDC2626);
        icon = Icons.emergency_rounded;
        displayStatus = 'Emergency';
        break;
      case 'taken':
        bg = isDark ? const Color(0xFF064E3B) : const Color(0xFFD1FAE5);
        textCol = const Color(0xFF00A36C);
        icon = Icons.check_circle_outline_rounded;
        displayStatus = 'Taken';
        break;
      default:
        bg = isDark ? const Color(0xFF374151) : const Color(0xFFF3F4F6);
        textCol = const Color(0xFF6B7280);
        icon = Icons.help_outline_rounded;
        displayStatus = 'Unknown';
    }

    return GestureDetector(
      onTap: () => _showRecordDetailSheet(item),
      child: Container(
        width: double.infinity,
        margin: const EdgeInsets.only(bottom: 12),
        padding: const EdgeInsets.all(16),
        decoration: BoxDecoration(
          color: cardBgColor,
          borderRadius: BorderRadius.circular(24),
          boxShadow: [
            BoxShadow(
              color: Colors.black.withValues(alpha: isDark ? 0.2 : 0.03),
              blurRadius: 10,
              offset: const Offset(0, 3),
            ),
          ],
        ),
        child: Row(
          children: [
            Container(
              width: 46,
              height: 46,
              decoration: BoxDecoration(color: bg, shape: BoxShape.circle),
              child: Icon(icon, color: textCol, size: 22),
            ),
            const SizedBox(width: 14),
            Expanded(
              child: Column(
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Text(
                    name,
                    style: TextStyle(
                        fontSize: 16,
                        fontWeight: FontWeight.bold,
                        color: primaryTextColor),
                  ),
                  const SizedBox(height: 2),
                  Row(
                    children: [
                      Expanded(
                        child: Text(
                          [
                            if (dosage.isNotEmpty) dosage,
                            if (comp.isNotEmpty) comp,
                            if (timeStr.isNotEmpty) timeStr,
                          ].join(' · '),
                          style: TextStyle(
                              fontSize: 13, color: secondaryTextColor),
                          maxLines: 1,
                          overflow: TextOverflow.ellipsis,
                        ),
                      ),
                      if (hasPhoto) ...[
                        const SizedBox(width: 6),
                        const Icon(Icons.camera_alt_outlined,
                            size: 13, color: Color(0xFF00A36C)),
                      ],
                    ],
                  ),
                ],
              ),
            ),
            const SizedBox(width: 8),
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 10, vertical: 5),
              decoration: BoxDecoration(
                  color: bg, borderRadius: BorderRadius.circular(16)),
              child: Text(
                displayStatus,
                style: TextStyle(
                    fontSize: 12, fontWeight: FontWeight.bold, color: textCol),
              ),
            ),
            if (_isDeletableRecord(item)) ...[
              const SizedBox(width: 4),
              IconButton(
                onPressed: _deletingLogIds.contains(item['docId'])
                    ? null
                    : () => _deleteSingleRecord(item),
                tooltip: 'Delete record',
                icon: Icon(
                  Icons.delete_outline_rounded,
                  size: 19,
                  color: secondaryTextColor,
                ),
                constraints:
                    const BoxConstraints(minWidth: 32, minHeight: 32),
                padding: EdgeInsets.zero,
                visualDensity: VisualDensity.compact,
              ),
            ],
          ],
        ),
      ),
    );
  }
}
