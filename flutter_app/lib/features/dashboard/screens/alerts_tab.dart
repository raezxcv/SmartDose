import 'dart:async';
import 'package:flutter/material.dart';
import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:firebase_auth/firebase_auth.dart';
import 'package:intl/intl.dart';
import 'package:lucide_icons_flutter/lucide_icons.dart';
import 'package:smartdose/shared/widgets/app_avatar.dart';
import 'package:smartdose/features/pairing/services/pairing_service.dart';
import 'package:smartdose/services/initial_data_stream.dart';
import 'package:smartdose/services/medication_confirmation_service.dart';
import 'package:smartdose/services/person_photo_url.dart';
import 'package:smartdose/shared/widgets/smartdose_loading.dart';

class PatientAlertsTab extends StatefulWidget {
  final FutureOr<void> Function()? onMarkAllRead;
  final bool showAppBar;
  final String? patientUid;
  final FirebaseFirestore? firestore;
  final String? Function()? currentUserUid;
  final Duration loadTimeout;

  const PatientAlertsTab({
    super.key,
    this.onMarkAllRead,
    this.showAppBar = true,
    this.patientUid,
    this.firestore,
    this.currentUserUid,
    this.loadTimeout = const Duration(seconds: 12),
  });

  @override
  State<PatientAlertsTab> createState() => _PatientAlertsTabState();
}

enum _AlertFilter { all, unread, read }

class _NotificationGroup {
  final QueryDocumentSnapshot<Map<String, dynamic>> primary;
  final List<String> docIds;
  final bool isRead;

  const _NotificationGroup({
    required this.primary,
    required this.docIds,
    required this.isRead,
  });

  int get repeatCount => docIds.length;
}

class _PatientAlertsTabState extends State<PatientAlertsTab> {
  Stream<QuerySnapshot<Map<String, dynamic>>>? _notificationsStream;
  final Set<String> _markingRead = {};
  final Set<String> _deletingDocIds = {};
  final Set<String> _confirmingLogIds = {};
  final Set<String> _confirmedLogIds = {};
  final Set<String> _closedLogIds = {};
  _AlertFilter _filter = _AlertFilter.all;
  bool _markingAllRead = false;
  bool _clearing = false;
  FirebaseFirestore get _db => widget.firestore ?? FirebaseFirestore.instance;
  String? get _currentUid => widget.currentUserUid != null
      ? widget.currentUserUid!()
      : FirebaseAuth.instance.currentUser?.uid;
  String? get _uid => widget.patientUid ?? _currentUid;

  @override
  void initState() {
    super.initState();
    _initStream();
  }

  @override
  void didUpdateWidget(PatientAlertsTab oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.patientUid != widget.patientUid) _initStream();
  }

  void _initStream() {
    final uid = _uid;
    _notificationsStream = uid == null
        ? null
        : withInitialDataDeadline(
            _db
                .collection('notifications')
                .doc(uid)
                .collection('items')
                .orderBy('createdAt', descending: true)
                .snapshots(),
            timeout: widget.loadTimeout);
  }

  void _readError() {
    if (mounted) {
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
          content: Text(
              'Could not mark notifications as read. Check your connection and try again.')));
    }
  }

  Future<Uri?> _personPhoto(Map<String, dynamic> data) async {
    final patient = data['patientUid'];
    final device = data['deviceId'];
    final photo = data['photoId'];
    if (patient is! String ||
        device is! String ||
        photo is! String ||
        !RegExp(r'^[A-Za-z0-9_-]{1,128}$').hasMatch(device)) {
      return null;
    }
    try {
      final snapshot = await _db
          .collection('devices')
          .doc(device)
          .get()
          .timeout(widget.loadTimeout);
      return personPhotoUrl(snapshot.data() ?? {}, patient, device, photo);
    } catch (_) {
      return null;
    }
  }

  void _showPersonPhoto(Map<String, dynamic> data) {
    final photo = _personPhoto(data);
    showDialog<void>(
        context: context,
        builder: (context) => AlertDialog(
              title: const Text('Person detected'),
              content: SizedBox(
                  width: 360,
                  child: FutureBuilder<Uri?>(
                    future: photo,
                    builder: (context, snapshot) {
                      if (snapshot.connectionState != ConnectionState.done) {
                        return const SizedBox(
                            height: 120,
                            child: Center(child: CircularProgressIndicator()));
                      }
                      final uri = snapshot.data;
                      if (uri == null) {
                        return const Text(
                            'Photo unavailable. Check the camera connection and patient access.');
                      }
                      return Image.network(uri.toString(),
                          fit: BoxFit.contain,
                          errorBuilder: (_, error, stack) => const Text(
                              'Photo unavailable. The Pi may be offline or the photo may have been removed.'));
                    },
                  )),
              actions: [
                TextButton(
                    onPressed: () => Navigator.pop(context),
                    child: const Text('Close'))
              ],
            ));
  }

  Future<void> _handleAcceptPairing(
      String docId, Map<String, dynamic> notifData) async {
    final uid = _uid;
    if (uid == null) return;

    try {
      final pairingService = PairingService();
      String? reqId = notifData['requestId'];

      if (reqId == null || reqId.isEmpty) {
        final pendingDocs = await FirebaseFirestore.instance
            .collection('pairing_requests')
            .where('patientUid', isEqualTo: uid)
            .where('status', isEqualTo: 'pending')
            .limit(1)
            .get();
        if (pendingDocs.docs.isNotEmpty) {
          reqId = pendingDocs.docs.first.id;
        }
      }

      if (reqId == null || reqId.isEmpty) {
        throw Exception(
            'Pairing request record not found or already processed.');
      }

      final reqDoc = await FirebaseFirestore.instance
          .collection('pairing_requests')
          .doc(reqId)
          .get();
      final reqData = reqDoc.data() ?? {};

      await pairingService.approvePairingRequest(reqId, {
        ...reqData,
        'patientUid': uid,
      });

      await FirebaseFirestore.instance
          .collection('notifications')
          .doc(uid)
          .collection('items')
          .doc(docId)
          .update({
        'status': 'approved',
        'isRead': true,
      });

      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(
            content: Row(
              children: [
                Icon(LucideIcons.checkCircle2, color: Colors.white, size: 20),
                SizedBox(width: 10),
                Text('Caregiver pairing request accepted!'),
              ],
            ),
            backgroundColor: Color(0xFF00A36C),
          ),
        );
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text(
                'Failed to accept request: ${e.toString().replaceAll('Exception: ', '')}'),
            backgroundColor: const Color(0xFFEF4444),
          ),
        );
      }
    }
  }

  Future<void> _handleDeclinePairing(
      String docId, Map<String, dynamic> notifData) async {
    final uid = _uid;
    if (uid == null) return;

    try {
      final pairingService = PairingService();
      String? reqId = notifData['requestId'];

      if (reqId == null || reqId.isEmpty) {
        final pendingDocs = await FirebaseFirestore.instance
            .collection('pairing_requests')
            .where('patientUid', isEqualTo: uid)
            .where('status', isEqualTo: 'pending')
            .limit(1)
            .get();
        if (pendingDocs.docs.isNotEmpty) {
          reqId = pendingDocs.docs.first.id;
        }
      }

      if (reqId != null && reqId.isNotEmpty) {
        await pairingService.rejectPairingRequest(reqId,
            caregiverUid: notifData['caregiverUid']);
      }

      await FirebaseFirestore.instance
          .collection('notifications')
          .doc(uid)
          .collection('items')
          .doc(docId)
          .update({
        'status': 'rejected',
        'isRead': true,
      });

      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(
            content: Text('Pairing request declined.'),
            backgroundColor: Color(0xFF6B7280),
          ),
        );
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Text('Failed to decline request: $e'),
            backgroundColor: const Color(0xFFEF4444),
          ),
        );
      }
    }
  }

  Future<void> _setDocsRead(List<String> docIds, bool isRead) async {
    final uid = _uid;
    if (uid == null || docIds.isEmpty) return;
    final pending =
        docIds.where((id) => !_markingRead.contains(id)).toList();
    if (pending.isEmpty) return;
    _markingRead.addAll(pending);
    try {
      final itemsRef =
          _db.collection('notifications').doc(uid).collection('items');
      if (pending.length == 1) {
        await itemsRef
            .doc(pending.first)
            .update({'isRead': isRead}).timeout(widget.loadTimeout);
      } else {
        for (var start = 0; start < pending.length; start += 450) {
          final batch = _db.batch();
          for (final id in pending.skip(start).take(450)) {
            batch.update(itemsRef.doc(id), {'isRead': isRead});
          }
          await batch.commit().timeout(widget.loadTimeout);
        }
      }
    } catch (_) {
      if (isRead) {
        _readError();
      } else if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
            content: Text(
                'Could not mark notifications as unread. Check your connection and try again.')));
      }
    } finally {
      _markingRead.removeAll(pending);
    }
  }

  Future<void> _deleteDocs(List<String> docIds,
      {bool showFeedback = true}) async {
    final uid = _uid;
    if (uid == null || docIds.isEmpty) return;
    final pending =
        docIds.where((id) => !_deletingDocIds.contains(id)).toList();
    if (pending.isEmpty) return;
    if (mounted) {
      setState(() => _deletingDocIds.addAll(pending));
    } else {
      _deletingDocIds.addAll(pending);
    }
    try {
      final itemsRef =
          _db.collection('notifications').doc(uid).collection('items');
      if (pending.length == 1) {
        await itemsRef.doc(pending.first).delete().timeout(widget.loadTimeout);
      } else {
        for (var start = 0; start < pending.length; start += 450) {
          final batch = _db.batch();
          for (final id in pending.skip(start).take(450)) {
            batch.delete(itemsRef.doc(id));
          }
          await batch.commit().timeout(widget.loadTimeout);
        }
      }
      if (showFeedback && mounted) {
        ScaffoldMessenger.of(context).showSnackBar(SnackBar(
          content: Text(pending.length == 1
              ? 'Notification removed.'
              : '${pending.length} notifications removed.'),
        ));
      }
    } catch (_) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
          content: Text(
              'Could not delete notification. Check your connection and try again.'),
          backgroundColor: Color(0xFFEF4444),
        ));
      }
    } finally {
      if (mounted) {
        setState(() => _deletingDocIds.removeAll(pending));
      } else {
        _deletingDocIds.removeAll(pending);
      }
    }
  }

  Future<void> _clearNotifications({
    required List<String> docIds,
    required bool confirmAll,
  }) async {
    if (_clearing || docIds.isEmpty) return;
    if (confirmAll) {
      final confirmed = await showDialog<bool>(
        context: context,
        builder: (ctx) => AlertDialog(
          title: const Text('Clear all notifications?'),
          content: Text(
              'Remove all ${docIds.length} notifications from this screen? Your medication history will stay intact.'),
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
              child: const Text('Clear all'),
            ),
          ],
        ),
      );
      if (confirmed != true || !mounted) return;
    }
    setState(() => _clearing = true);
    try {
      await _deleteDocs(docIds);
    } finally {
      if (mounted) setState(() => _clearing = false);
    }
  }

  Future<void> _confirmDoseTaken(
      List<String> notifDocIds, String logId, String patientUid) async {
    final actor = _currentUid;
    final inboxUid = _uid;
    if (actor == null ||
        inboxUid == null ||
        actor != patientUid ||
        !_confirmingLogIds.add(logId)) {
      return;
    }
    setState(() {});
    try {
      await MedicationConfirmationService(
        _db,
        timeout: widget.loadTimeout,
        serverConfirm:
            widget.firestore == null ? confirmDoseTakenViaServer : null,
      ).confirmTaken(logId: logId, patientUid: patientUid, actorUid: actor);
      if (mounted) {
        setState(() => _confirmedLogIds.add(logId));
      }
      final itemsRef =
          _db.collection('notifications').doc(inboxUid).collection('items');
      final batch = _db.batch();
      for (final docId in notifDocIds) {
        batch.update(itemsRef.doc(docId), {'isRead': true});
      }
      batch.update(itemsRef.doc('dispense_$logId'), {'isRead': true});
      await batch
          .commit()
          .timeout(widget.loadTimeout)
          .catchError((Object _) {});
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(
            content: Text('Medication marked as taken. Reminders stopped.'),
            backgroundColor: Color(0xFF00A36C),
          ),
        );
      }
    } on StateError {
      if (mounted) {
        setState(() => _closedLogIds.add(logId));
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(
            content: Text('This dose has already been confirmed or expired.'),
          ),
        );
      }
    } catch (_) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          const SnackBar(
            content: Text(
                'Could not confirm medication right now. Check connection and try again.'),
            backgroundColor: Color(0xFFEF4444),
          ),
        );
      }
    } finally {
      if (mounted) {
        setState(() => _confirmingLogIds.remove(logId));
      } else {
        _confirmingLogIds.remove(logId);
      }
    }
  }

  Future<void> _markAllReadInternal() async {
    if (_markingAllRead) return;
    final uid = _uid;
    if (uid == null) return;
    _markingAllRead = true;
    try {
      if (widget.onMarkAllRead != null) {
        await Future<void>.sync(widget.onMarkAllRead!)
            .timeout(widget.loadTimeout);
        return;
      }
      final unreadDocs = await _db
          .collection('notifications')
          .doc(uid)
          .collection('items')
          .where('isRead', isEqualTo: false)
          .get()
          .timeout(widget.loadTimeout);
      for (var start = 0; start < unreadDocs.docs.length; start += 450) {
        final batch = _db.batch();
        for (final doc in unreadDocs.docs.skip(start).take(450)) {
          batch.update(doc.reference, {'isRead': true});
        }
        await batch.commit().timeout(widget.loadTimeout);
      }
    } catch (_) {
      _readError();
    } finally {
      _markingAllRead = false;
    }
  }

  String _formatTimestamp(dynamic createdAt) {
    if (createdAt == null) return 'Just now';
    DateTime dt;
    if (createdAt is Timestamp) {
      dt = createdAt.toDate();
    } else {
      return 'Just now';
    }
    final now = DateTime.now();
    final diff = now.difference(dt);
    if (diff.inMinutes < 1) return 'Just now';
    if (diff.inMinutes < 60) return '${diff.inMinutes} min ago';
    if (diff.inHours < 24) return '${diff.inHours}h ago';
    if (diff.inDays == 1) {
      return 'Yesterday, ${DateFormat('hh:mm a').format(dt)}';
    }
    if (diff.inDays < 7) return '${diff.inDays} days ago';
    return DateFormat('MMM d, hh:mm a').format(dt);
  }

  List<_NotificationGroup> _groupNotifications(
      List<QueryDocumentSnapshot<Map<String, dynamic>>> docs) {
    final groups = <_NotificationGroup>[];
    final reminderIndexByLog = <String, int>{};

    for (final doc in docs) {
      final data = doc.data();
      final type = data['type'] as String? ?? 'info';
      final sourceLogId = data['sourceLogId'];
      final isRead = data['isRead'] as bool? ?? false;

      if (type == 'reminder' &&
          sourceLogId is String &&
          sourceLogId.isNotEmpty) {
        final existingIdx = reminderIndexByLog[sourceLogId];
        if (existingIdx != null) {
          final existing = groups[existingIdx];
          groups[existingIdx] = _NotificationGroup(
            primary: existing.primary,
            docIds: [...existing.docIds, doc.id],
            isRead: existing.isRead && isRead,
          );
          continue;
        }
        reminderIndexByLog[sourceLogId] = groups.length;
      }

      groups.add(_NotificationGroup(
        primary: doc,
        docIds: [doc.id],
        isRead: isRead,
      ));
    }
    return groups;
  }

  Widget _buildClearMenu({
    required List<String> allDocIds,
    required List<String> readDocIds,
    required Color textColor,
    bool compactIcon = false,
  }) {
    return PopupMenuButton<String>(
      enabled: !_clearing && allDocIds.isNotEmpty,
      tooltip: 'Clear notifications',
      onSelected: (value) {
        if (value == 'clear_read') {
          _clearNotifications(docIds: readDocIds, confirmAll: false);
        } else if (value == 'clear_all') {
          _clearNotifications(docIds: allDocIds, confirmAll: true);
        }
      },
      itemBuilder: (context) => [
        PopupMenuItem<String>(
          value: 'clear_read',
          enabled: readDocIds.isNotEmpty,
          child: Row(
            children: [
              const Icon(LucideIcons.checkCheck, size: 16),
              const SizedBox(width: 8),
              Text('Clear read (${readDocIds.length})'),
            ],
          ),
        ),
        PopupMenuItem<String>(
          value: 'clear_all',
          enabled: allDocIds.isNotEmpty,
          child: Row(
            children: [
              const Icon(Icons.delete_sweep_outlined,
                  size: 16, color: Color(0xFFEF4444)),
              const SizedBox(width: 8),
              Text(
                'Clear all (${allDocIds.length})',
                style: const TextStyle(color: Color(0xFFEF4444)),
              ),
            ],
          ),
        ),
      ],
      child: compactIcon
          ? Padding(
              padding: const EdgeInsets.all(8),
              child: Icon(Icons.delete_sweep_outlined, color: textColor),
            )
          : Container(
              padding:
                  const EdgeInsets.symmetric(horizontal: 10, vertical: 6),
              decoration: BoxDecoration(
                color: const Color(0xFFEF4444).withValues(alpha: 0.1),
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
    );
  }

  Widget _buildFilterChip({
    required String label,
    required _AlertFilter value,
    required bool isDark,
    required Color primaryTextColor,
  }) {
    final selected = _filter == value;
    const emerald = Color(0xFF00A36C);
    return ChoiceChip(
      label: Text(label),
      selected: selected,
      onSelected: (_) => setState(() => _filter = value),
      selectedColor: emerald,
      backgroundColor:
          isDark ? const Color(0xFF1E293B) : const Color(0xFFF1F5F9),
      labelStyle: TextStyle(
        fontSize: 12,
        fontWeight: FontWeight.w700,
        color: selected
            ? Colors.white
            : primaryTextColor.withValues(alpha: 0.75),
      ),
      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
      side: BorderSide.none,
      visualDensity: VisualDensity.compact,
    );
  }

  @override
  Widget build(BuildContext context) {
    final theme = Theme.of(context);
    final isDark = theme.brightness == Brightness.dark;
    final cardBgColor = theme.cardTheme.color ?? theme.colorScheme.surface;
    final primaryTextColor = theme.colorScheme.onSurface;
    final secondaryTextColor = primaryTextColor.withValues(alpha: 0.65);

    final content = StreamBuilder<QuerySnapshot<Map<String, dynamic>>>(
      stream: _notificationsStream,
      builder: (context, snapshot) {
        if (snapshot.hasError) {
          return Padding(
            padding: const EdgeInsets.all(24),
            child: Column(mainAxisSize: MainAxisSize.min, children: [
              const Text(
                  'Could not load notifications. Check your connection and try again.',
                  textAlign: TextAlign.center),
              const SizedBox(height: 12),
              FilledButton(
                  onPressed: () => setState(_initStream),
                  child: const Text('Retry')),
            ]),
          );
        }
        if (!snapshot.hasData &&
            snapshot.connectionState == ConnectionState.waiting) {
          return const Center(child: SmartDoseLoading(size: 80));
        }
        final docs = snapshot.data?.docs ?? [];
        final groups = _groupNotifications(docs);
        final allDocIds = docs.map((d) => d.id).toList();
        final readDocIds = docs
            .where((d) => d.data()['isRead'] as bool? ?? false)
            .map((d) => d.id)
            .toList();
        final unreadCount = docs.length - readDocIds.length;
        final unreadGroupCount = groups.where((g) => !g.isRead).length;
        final readGroupCount = groups.length - unreadGroupCount;
        final visibleGroups = groups.where((g) {
          switch (_filter) {
            case _AlertFilter.unread:
              return !g.isRead;
            case _AlertFilter.read:
              return g.isRead;
            case _AlertFilter.all:
              return true;
          }
        }).toList();

        return SingleChildScrollView(
          physics: const BouncingScrollPhysics(),
          padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 16),
          child: Column(
            crossAxisAlignment: CrossAxisAlignment.start,
            children: [
              Row(
                mainAxisAlignment: MainAxisAlignment.spaceBetween,
                crossAxisAlignment: CrossAxisAlignment.start,
                children: [
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          'Notifications',
                          style: TextStyle(
                            fontSize: 28,
                            fontWeight: FontWeight.w900,
                            color: primaryTextColor,
                            letterSpacing: -0.5,
                          ),
                        ),
                        const SizedBox(height: 4),
                        Text(
                          unreadCount > 0
                              ? '$unreadCount unread alert${unreadCount == 1 ? '' : 's'}'
                              : 'All caught up!',
                          style: TextStyle(
                              fontSize: 15, color: secondaryTextColor),
                        ),
                      ],
                    ),
                  ),
                  if (docs.isNotEmpty)
                    Row(
                      mainAxisSize: MainAxisSize.min,
                      children: [
                        if (unreadCount > 0) ...[
                          GestureDetector(
                            onTap: _markAllReadInternal,
                            child: const Text(
                              'Mark all read',
                              style: TextStyle(
                                  fontSize: 14,
                                  fontWeight: FontWeight.bold,
                                  color: Color(0xFF00A36C)),
                            ),
                          ),
                          const SizedBox(width: 10),
                        ],
                        _buildClearMenu(
                          allDocIds: allDocIds,
                          readDocIds: readDocIds,
                          textColor: primaryTextColor,
                        ),
                      ],
                    ),
                ],
              ),
              if (docs.isNotEmpty) ...[
                const SizedBox(height: 14),
                SingleChildScrollView(
                  scrollDirection: Axis.horizontal,
                  child: Row(
                    children: [
                      _buildFilterChip(
                        label: 'All (${groups.length})',
                        value: _AlertFilter.all,
                        isDark: isDark,
                        primaryTextColor: primaryTextColor,
                      ),
                      const SizedBox(width: 8),
                      _buildFilterChip(
                        label: 'Unread ($unreadGroupCount)',
                        value: _AlertFilter.unread,
                        isDark: isDark,
                        primaryTextColor: primaryTextColor,
                      ),
                      const SizedBox(width: 8),
                      _buildFilterChip(
                        label: 'Read ($readGroupCount)',
                        value: _AlertFilter.read,
                        isDark: isDark,
                        primaryTextColor: primaryTextColor,
                      ),
                    ],
                  ),
                ),
              ],
              const SizedBox(height: 18),
              if (docs.isEmpty)
                Container(
                  width: double.infinity,
                  padding: const EdgeInsets.all(40),
                  decoration: BoxDecoration(
                      color: cardBgColor,
                      borderRadius: BorderRadius.circular(24)),
                  child: Column(
                    children: [
                      Icon(LucideIcons.bell,
                          size: 48,
                          color: secondaryTextColor.withValues(alpha: 0.4)),
                      const SizedBox(height: 16),
                      Text('No notifications yet',
                          style: TextStyle(
                              fontSize: 18,
                              fontWeight: FontWeight.bold,
                              color: primaryTextColor)),
                      const SizedBox(height: 8),
                      Text(
                          'Dispensing events, missed doses, and low stock alerts will appear here.',
                          textAlign: TextAlign.center,
                          style: TextStyle(
                              fontSize: 14, color: secondaryTextColor)),
                    ],
                  ),
                )
              else if (visibleGroups.isEmpty)
                Container(
                  width: double.infinity,
                  padding: const EdgeInsets.all(32),
                  decoration: BoxDecoration(
                      color: cardBgColor,
                      borderRadius: BorderRadius.circular(24)),
                  child: Column(
                    children: [
                      Icon(
                        _filter == _AlertFilter.unread
                            ? LucideIcons.checkCheck
                            : LucideIcons.bell,
                        size: 40,
                        color: secondaryTextColor.withValues(alpha: 0.45),
                      ),
                      const SizedBox(height: 12),
                      Text(
                        _filter == _AlertFilter.unread
                            ? 'No unread notifications'
                            : 'No read notifications',
                        style: TextStyle(
                            fontSize: 17,
                            fontWeight: FontWeight.bold,
                            color: primaryTextColor),
                      ),
                      const SizedBox(height: 10),
                      TextButton(
                        onPressed: () =>
                            setState(() => _filter = _AlertFilter.all),
                        child: const Text('Show all notifications'),
                      ),
                    ],
                  ),
                )
              else
                Builder(builder: (context) {
                  final resolvedLogIds = <String>{
                    ..._confirmedLogIds,
                    ..._closedLogIds,
                    for (final doc in docs)
                      if ((doc.data()['type'] == 'taken' ||
                              doc.data()['type'] == 'missed') &&
                          doc.data()['sourceLogId'] is String)
                        doc.data()['sourceLogId'] as String,
                  };
                  return Column(
                    children: visibleGroups.map((group) {
                      final doc = group.primary;
                      final data = doc.data();
                      final docId = doc.id;
                      final title = data['title'] as String? ?? 'Alert';
                      final body = data['body'] ?? data['desc'] ?? '';
                      final type = data['type'] as String? ?? 'info';
                      final isRead = group.isRead;
                      final isDeleting = group.docIds
                          .any((id) => _deletingDocIds.contains(id));
                      final createdAt = data['createdAt'];
                      final timeStr = _formatTimestamp(createdAt);
                      final rawSourceLogId = data['sourceLogId'];
                      final rawLogId = data['logId'];
                      final sourceLogId =
                          rawSourceLogId is String && rawSourceLogId.isNotEmpty
                              ? rawSourceLogId
                              : (type == 'dispense' &&
                                      title == 'Medication dispensed' &&
                                      rawLogId is String &&
                                      rawLogId.isNotEmpty
                                  ? rawLogId
                                  : null);
                      final alertPatientUid = data['patientUid'];
                      final isPatientActor = alertPatientUid is String &&
                          _currentUid != null &&
                          _currentUid == alertPatientUid;
                      final isPendingIntakeAlert = sourceLogId != null &&
                          (type == 'reminder' ||
                              (type == 'dispense' &&
                                  title == 'Medication dispensed')) &&
                          !resolvedLogIds.contains(sourceLogId);
                      final canConfirmTaken =
                          isPatientActor && isPendingIntakeAlert;
                      final waitingForPatientConfirm =
                          !isPatientActor && isPendingIntakeAlert;
                      final isConfirming = sourceLogId != null &&
                          _confirmingLogIds.contains(sourceLogId);
                      final confirmedHere = sourceLogId != null &&
                          _confirmedLogIds.contains(sourceLogId);

                      if (type == 'pairing_request') {
                        return _buildPairingRequestCard(
                          context: context,
                          docId: docId,
                          data: data,
                          isDark: isDark,
                          cardBgColor: cardBgColor,
                          primaryTextColor: primaryTextColor,
                          secondaryTextColor: secondaryTextColor,
                          timeStr: timeStr,
                          isRead: isRead,
                        );
                      }

                    Color color;
                    Color bgColor;
                    IconData icon;

                    switch (type) {
                      case 'missed':
                        color = const Color(0xFFEF4444);
                        bgColor = isDark
                            ? const Color(0xFF7F1D1D)
                            : const Color(0xFFFEE2E2);
                        icon = LucideIcons.xCircle;
                        break;
                      case 'stock':
                        color = const Color(0xFFF59E0B);
                        bgColor = isDark
                            ? const Color(0xFF78350F)
                            : const Color(0xFFFEF3C7);
                        icon = LucideIcons.package;
                        break;
                      case 'device':
                        color = const Color(0xFF10B981);
                        bgColor = isDark
                            ? const Color(0xFF064E3B)
                            : const Color(0xFFD1FAE5);
                        icon = LucideIcons.wifi;
                        break;
                      case 'emergency':
                        color = const Color(0xFFEF4444);
                        bgColor = isDark
                            ? const Color(0xFF7F1D1D)
                            : const Color(0xFFFEE2E2);
                        icon = LucideIcons.siren;
                        break;
                      case 'reminder':
                        color = const Color(0xFFD97706);
                        bgColor = isDark
                            ? const Color(0xFF78350F)
                            : const Color(0xFFFEF3C7);
                        icon = LucideIcons.alarmClock;
                        break;
                      case 'taken':
                        color = const Color(0xFF10B981);
                        bgColor = isDark
                            ? const Color(0xFF064E3B)
                            : const Color(0xFFD1FAE5);
                        icon = LucideIcons.checkCircle;
                        break;
                      default: // 'ready', 'info', etc.
                        color = const Color(0xFF10B981);
                        bgColor = isDark
                            ? const Color(0xFF064E3B)
                            : const Color(0xFFD1FAE5);
                        icon = LucideIcons.bell;
                    }

                    final unreadCardBg = isDark
                        ? const Color(0xFF1E293B)
                        : const Color(0xFFF0FDF9);
                    final readCardBg =
                        isDark ? const Color(0xFF1E293B) : Colors.white;

                    return Dismissible(
                      key: ValueKey('alert_${group.docIds.join('_')}'),
                      direction: DismissDirection.endToStart,
                      background: Container(
                        margin: const EdgeInsets.only(bottom: 14),
                        padding: const EdgeInsets.symmetric(horizontal: 20),
                        alignment: Alignment.centerRight,
                        decoration: BoxDecoration(
                          color: const Color(0xFFEF4444),
                          borderRadius: BorderRadius.circular(24),
                        ),
                        child: const Icon(
                          Icons.delete_outline_rounded,
                          color: Colors.white,
                          size: 26,
                        ),
                      ),
                      onDismissed: (_) => _deleteDocs(group.docIds),
                      child: GestureDetector(
                        onTap: () {
                          if (!isRead) _setDocsRead(group.docIds, true);
                          if (type == 'person_detected') _showPersonPhoto(data);
                        },
                        child: AnimatedContainer(
                          duration: const Duration(milliseconds: 200),
                          margin: const EdgeInsets.only(bottom: 14),
                          padding: const EdgeInsets.all(18),
                          decoration: BoxDecoration(
                            color: isRead ? readCardBg : unreadCardBg,
                            borderRadius: BorderRadius.circular(24),
                            border: Border.all(
                              color: isRead
                                  ? theme.dividerColor
                                  : const Color(0xFF00A36C)
                                      .withValues(alpha: 0.5),
                              width: isRead ? 1 : 1.5,
                            ),
                            boxShadow: [
                              BoxShadow(
                                color: Colors.black
                                    .withValues(alpha: isDark ? 0.2 : 0.03),
                                blurRadius: 12,
                                offset: const Offset(0, 4),
                              ),
                            ],
                          ),
                          child: Row(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Container(
                                width: 46,
                                height: 46,
                                decoration: BoxDecoration(
                                    color: bgColor, shape: BoxShape.circle),
                                child: Icon(icon, color: color, size: 22),
                              ),
                              const SizedBox(width: 14),
                              Expanded(
                                child: Column(
                                  crossAxisAlignment: CrossAxisAlignment.start,
                                  children: [
                                    Row(
                                      mainAxisAlignment:
                                          MainAxisAlignment.spaceBetween,
                                      children: [
                                        Expanded(
                                          child: Text(
                                            title,
                                            style: TextStyle(
                                              fontSize: 16,
                                              fontWeight: isRead
                                                  ? FontWeight.w600
                                                  : FontWeight.bold,
                                              color: primaryTextColor,
                                            ),
                                          ),
                                        ),
                                        if (group.repeatCount > 1) ...[
                                          Container(
                                            margin:
                                                const EdgeInsets.only(right: 6),
                                            padding: const EdgeInsets.symmetric(
                                                horizontal: 7, vertical: 3),
                                            decoration: BoxDecoration(
                                              color: isDark
                                                  ? const Color(0xFF334155)
                                                  : const Color(0xFFE2E8F0),
                                              borderRadius:
                                                  BorderRadius.circular(10),
                                            ),
                                            child: Text(
                                              '×${group.repeatCount}',
                                              style: TextStyle(
                                                fontSize: 11,
                                                fontWeight: FontWeight.bold,
                                                color: secondaryTextColor,
                                              ),
                                            ),
                                          ),
                                        ],
                                        if (!isRead)
                                          Container(
                                            padding: const EdgeInsets.symmetric(
                                                horizontal: 8, vertical: 3),
                                            decoration: BoxDecoration(
                                              color: isDark
                                                  ? const Color(0xFF064E3B)
                                                  : const Color(0xFFD1FAE5),
                                              borderRadius:
                                                  BorderRadius.circular(10),
                                            ),
                                            child: const Text(
                                              'New',
                                              style: TextStyle(
                                                  fontSize: 11,
                                                  fontWeight: FontWeight.bold,
                                                  color: Color(0xFF00A36C)),
                                            ),
                                          ),
                                      ],
                                    ),
                                    if (body.isNotEmpty) ...[
                                      const SizedBox(height: 6),
                                      Text(
                                        body,
                                        style: TextStyle(
                                            fontSize: 13,
                                            height: 1.4,
                                            color: secondaryTextColor),
                                      ),
                                    ],
                                    if (canConfirmTaken) ...[
                                      const SizedBox(height: 12),
                                      SizedBox(
                                        width: double.infinity,
                                        child: FilledButton.icon(
                                          onPressed: isConfirming
                                              ? null
                                              : () => _confirmDoseTaken(
                                                    group.docIds,
                                                    sourceLogId,
                                                    alertPatientUid,
                                                  ),
                                          style: FilledButton.styleFrom(
                                            backgroundColor:
                                                const Color(0xFF00A36C),
                                            foregroundColor: Colors.white,
                                            padding: const EdgeInsets.symmetric(
                                                vertical: 10, horizontal: 14),
                                            shape: RoundedRectangleBorder(
                                              borderRadius:
                                                  BorderRadius.circular(14),
                                            ),
                                          ),
                                          icon: isConfirming
                                              ? const SizedBox(
                                                  width: 16,
                                                  height: 16,
                                                  child:
                                                      CircularProgressIndicator(
                                                    strokeWidth: 2,
                                                    color: Colors.white,
                                                  ),
                                                )
                                              : const Icon(
                                                  LucideIcons.checkCircle2,
                                                  size: 18),
                                          label: Text(
                                            isConfirming
                                                ? 'Confirming...'
                                                : 'Mark as Taken',
                                            style: const TextStyle(
                                                fontWeight: FontWeight.w600),
                                          ),
                                        ),
                                      ),
                                    ] else if (waitingForPatientConfirm) ...[
                                      const SizedBox(height: 8),
                                      Text(
                                        'Waiting for patient to confirm in SmartDose',
                                        style: TextStyle(
                                            fontSize: 12,
                                            fontWeight: FontWeight.w500,
                                            color: secondaryTextColor),
                                      ),
                                    ] else if (confirmedHere) ...[
                                      const SizedBox(height: 8),
                                      const Text(
                                        'Confirmed taken',
                                        style: TextStyle(
                                            fontSize: 12,
                                            fontWeight: FontWeight.w600,
                                            color: Color(0xFF00A36C)),
                                      ),
                                    ],
                                    const SizedBox(height: 8),
                                    Row(
                                      children: [
                                        Expanded(
                                          child: Text(
                                            timeStr,
                                            style: TextStyle(
                                                fontSize: 12,
                                                fontWeight: FontWeight.w500,
                                                color: secondaryTextColor
                                                    .withValues(alpha: 0.8)),
                                          ),
                                        ),
                                        IconButton(
                                          icon: Icon(
                                            isRead
                                                ? Icons
                                                    .mark_email_unread_outlined
                                                : Icons
                                                    .mark_email_read_outlined,
                                            size: 18,
                                            color: secondaryTextColor,
                                          ),
                                          tooltip: isRead
                                              ? 'Mark as unread'
                                              : 'Mark as read',
                                          constraints: const BoxConstraints(
                                              minWidth: 34, minHeight: 34),
                                          padding: EdgeInsets.zero,
                                          visualDensity: VisualDensity.compact,
                                          onPressed: () => _setDocsRead(
                                              group.docIds, !isRead),
                                        ),
                                        IconButton(
                                          icon: const Icon(
                                            Icons.delete_outline_rounded,
                                            size: 18,
                                            color: Color(0xFFEF4444),
                                          ),
                                          tooltip: 'Delete notification',
                                          constraints: const BoxConstraints(
                                              minWidth: 34, minHeight: 34),
                                          padding: EdgeInsets.zero,
                                          visualDensity: VisualDensity.compact,
                                          onPressed: isDeleting
                                              ? null
                                              : () =>
                                                  _deleteDocs(group.docIds),
                                        ),
                                      ],
                                    ),
                                  ],
                                ),
                              ),
                            ],
                          ),
                        ),
                      ),
                    );
                  }).toList(),
                );
                }),
            ],
          ),
        );
      },
    );

    if (!widget.showAppBar) return content;

    return Scaffold(
      backgroundColor: theme.scaffoldBackgroundColor,
      appBar: AppBar(
        backgroundColor: cardBgColor,
        elevation: 0,
        leading: IconButton(
          icon: Icon(Icons.arrow_back_ios_new_rounded, color: primaryTextColor),
          onPressed: () => Navigator.pop(context),
        ),
        title: Text(
          'Notifications',
          style: TextStyle(
              color: primaryTextColor,
              fontWeight: FontWeight.bold,
              fontSize: 18),
        ),
        actions: [
          IconButton(
            icon: const Icon(LucideIcons.checkCheck, color: Color(0xFF00A36C)),
            onPressed: _markAllReadInternal,
            tooltip: 'Mark all read',
          ),
        ],
      ),
      body: content,
    );
  }

  Widget _buildPairingRequestCard({
    required BuildContext context,
    required String docId,
    required Map<String, dynamic> data,
    required bool isDark,
    required Color cardBgColor,
    required Color primaryTextColor,
    required Color secondaryTextColor,
    required String timeStr,
    required bool isRead,
  }) {
    final currentUid = _currentUid;
    final caregiverUid = data['caregiverUid'] as String?;
    final patientUid = data['patientUid'] as String?;

    // Determine whether the viewer is the caregiver requester or the patient recipient
    final bool isCaregiverViewer =
        (currentUid != null && currentUid == caregiverUid) ||
            (patientUid != null &&
                currentUid != null &&
                currentUid != patientUid) ||
            (widget.patientUid != null &&
                currentUid != null &&
                widget.patientUid != currentUid);

    final status = (data['status'] as String? ?? 'pending').toLowerCase();

    // Check expiration: marked expired or pending older than 24 hours
    bool isExpired = status == 'expired';
    if (status == 'pending') {
      final exp = data['expiresAt'];
      if (exp is Timestamp && exp.toDate().isBefore(DateTime.now())) {
        isExpired = true;
      } else {
        final reqAt = data['requestedAt'] ?? data['createdAt'];
        if (reqAt is Timestamp &&
            DateTime.now().difference(reqAt.toDate()).inHours >= 24) {
          isExpired = true;
        }
      }
    }

    final isPending = status == 'pending' && !isExpired;
    final isApproved =
        status == 'approved' || status == 'active' || status == 'accepted';
    final isRejected = status == 'rejected' || status == 'declined';
    final isUnlinked = status == 'unlinked';

    final displayName = isCaregiverViewer
        ? (data['patientName'] as String? ?? 'Patient')
        : (data['caregiverName'] as String? ?? 'Caregiver');
    final displayPhoto = isCaregiverViewer
        ? (data['patientPhoto'] as String?)
        : (data['caregiverPhoto'] as String?);
    final relationship = data['relationship'] as String? ??
        (isCaregiverViewer ? 'Patient Connection' : 'Primary Caregiver');

    final body = data['body'] as String? ??
        (isCaregiverViewer
            ? (isPending
                ? 'Pairing request sent to $displayName. Awaiting patient approval.'
                : 'Connection request for $displayName.')
            : '$displayName requested to connect with your account.');

    const emerald = Color(0xFF00A36C);

    return Container(
      margin: const EdgeInsets.only(bottom: 16),
      padding: const EdgeInsets.all(18),
      decoration: BoxDecoration(
        color: isDark ? const Color(0xFF1E293B) : Colors.white,
        borderRadius: BorderRadius.circular(24),
        border: Border.all(
          color: isPending
              ? emerald.withValues(alpha: 0.6)
              : Colors.grey.withValues(alpha: 0.2),
          width: isPending ? 2 : 1,
        ),
        boxShadow: [
          BoxShadow(
            color: (isPending ? emerald : Colors.black)
                .withValues(alpha: isDark ? 0.2 : 0.05),
            blurRadius: 14,
            offset: const Offset(0, 4),
          ),
        ],
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Row(
            children: [
              AppAvatar(
                name: displayName,
                photoUrl: displayPhoto,
                size: 46,
                showGradientBorder: true,
              ),
              const SizedBox(width: 14),
              Expanded(
                child: Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    Row(
                      mainAxisAlignment: MainAxisAlignment.spaceBetween,
                      children: [
                        Expanded(
                          child: Text(
                            displayName,
                            style: TextStyle(
                              fontSize: 16,
                              fontWeight: FontWeight.bold,
                              color: primaryTextColor,
                            ),
                            maxLines: 1,
                            overflow: TextOverflow.ellipsis,
                          ),
                        ),
                        if (isCaregiverViewer) ...[
                          if (isPending)
                            Container(
                              padding: const EdgeInsets.symmetric(
                                  horizontal: 8, vertical: 3),
                              decoration: BoxDecoration(
                                color: isDark
                                    ? const Color(0xFF2D251E)
                                    : const Color(0xFFFEF3C7),
                                borderRadius: BorderRadius.circular(10),
                              ),
                              child: const Text(
                                'Request Sent',
                                style: TextStyle(
                                    fontSize: 11,
                                    fontWeight: FontWeight.bold,
                                    color: Color(0xFFD97706)),
                              ),
                            )
                          else if (isApproved)
                            Container(
                              padding: const EdgeInsets.symmetric(
                                  horizontal: 8, vertical: 3),
                              decoration: BoxDecoration(
                                color: const Color(0xFF10B981)
                                    .withValues(alpha: 0.15),
                                borderRadius: BorderRadius.circular(10),
                              ),
                              child: const Text(
                                'Connected',
                                style: TextStyle(
                                    fontSize: 11,
                                    fontWeight: FontWeight.bold,
                                    color: Color(0xFF10B981)),
                              ),
                            )
                          else if (isExpired)
                            Container(
                              padding: const EdgeInsets.symmetric(
                                  horizontal: 8, vertical: 3),
                              decoration: BoxDecoration(
                                color: Colors.grey.withValues(alpha: 0.2),
                                borderRadius: BorderRadius.circular(10),
                              ),
                              child: Text(
                                'Request Expired',
                                style: TextStyle(
                                    fontSize: 11,
                                    fontWeight: FontWeight.bold,
                                    color: secondaryTextColor),
                              ),
                            )
                          else if (isRejected)
                            Container(
                              padding: const EdgeInsets.symmetric(
                                  horizontal: 8, vertical: 3),
                              decoration: BoxDecoration(
                                color: const Color(0xFFEF4444)
                                    .withValues(alpha: 0.15),
                                borderRadius: BorderRadius.circular(10),
                              ),
                              child: const Text(
                                'Declined',
                                style: TextStyle(
                                    fontSize: 11,
                                    fontWeight: FontWeight.bold,
                                    color: Color(0xFFEF4444)),
                              ),
                            )
                          else if (isUnlinked)
                            Container(
                              padding: const EdgeInsets.symmetric(
                                  horizontal: 8, vertical: 3),
                              decoration: BoxDecoration(
                                color: Colors.grey.withValues(alpha: 0.2),
                                borderRadius: BorderRadius.circular(10),
                              ),
                              child: Text(
                                'Not Connected',
                                style: TextStyle(
                                    fontSize: 11,
                                    fontWeight: FontWeight.bold,
                                    color: secondaryTextColor),
                              ),
                            ),
                        ] else ...[
                          if (isPending)
                            Container(
                              padding: const EdgeInsets.symmetric(
                                  horizontal: 8, vertical: 3),
                              decoration: BoxDecoration(
                                color: isDark
                                    ? const Color(0xFF1E2D25)
                                    : const Color(0xFFE8F8F0),
                                borderRadius: BorderRadius.circular(10),
                              ),
                              child: const Text(
                                'Action Required',
                                style: TextStyle(
                                    fontSize: 11,
                                    fontWeight: FontWeight.bold,
                                    color: emerald),
                              ),
                            )
                          else if (isApproved)
                            Container(
                              padding: const EdgeInsets.symmetric(
                                  horizontal: 8, vertical: 3),
                              decoration: BoxDecoration(
                                color: const Color(0xFF10B981)
                                    .withValues(alpha: 0.15),
                                borderRadius: BorderRadius.circular(10),
                              ),
                              child: const Text(
                                'Connected',
                                style: TextStyle(
                                    fontSize: 11,
                                    fontWeight: FontWeight.bold,
                                    color: Color(0xFF10B981)),
                              ),
                            )
                          else if (isExpired)
                            Container(
                              padding: const EdgeInsets.symmetric(
                                  horizontal: 8, vertical: 3),
                              decoration: BoxDecoration(
                                color: Colors.grey.withValues(alpha: 0.2),
                                borderRadius: BorderRadius.circular(10),
                              ),
                              child: Text(
                                'Request Expired',
                                style: TextStyle(
                                    fontSize: 11,
                                    fontWeight: FontWeight.bold,
                                    color: secondaryTextColor),
                              ),
                            )
                          else if (isRejected)
                            Container(
                              padding: const EdgeInsets.symmetric(
                                  horizontal: 8, vertical: 3),
                              decoration: BoxDecoration(
                                color: Colors.grey.withValues(alpha: 0.2),
                                borderRadius: BorderRadius.circular(10),
                              ),
                              child: Text(
                                'Declined',
                                style: TextStyle(
                                    fontSize: 11,
                                    fontWeight: FontWeight.bold,
                                    color: secondaryTextColor),
                              ),
                            )
                          else if (isUnlinked)
                            Container(
                              padding: const EdgeInsets.symmetric(
                                  horizontal: 8, vertical: 3),
                              decoration: BoxDecoration(
                                color: Colors.grey.withValues(alpha: 0.2),
                                borderRadius: BorderRadius.circular(10),
                              ),
                              child: Text(
                                'Not Connected',
                                style: TextStyle(
                                    fontSize: 11,
                                    fontWeight: FontWeight.bold,
                                    color: secondaryTextColor),
                              ),
                            ),
                        ],
                      ],
                    ),
                    const SizedBox(height: 3),
                    Text(
                      relationship,
                      style: const TextStyle(
                          fontSize: 12,
                          fontWeight: FontWeight.w600,
                          color: emerald),
                    ),
                  ],
                ),
              ),
            ],
          ),
          const SizedBox(height: 12),
          Text(
            body,
            style:
                TextStyle(fontSize: 13, height: 1.4, color: secondaryTextColor),
          ),
          const SizedBox(height: 8),
          Row(
            children: [
              Expanded(
                child: Text(
                  timeStr,
                  style: TextStyle(
                      fontSize: 12,
                      fontWeight: FontWeight.w500,
                      color: secondaryTextColor.withValues(alpha: 0.7)),
                ),
              ),
              IconButton(
                icon: Icon(
                  isRead
                      ? Icons.mark_email_unread_outlined
                      : Icons.mark_email_read_outlined,
                  size: 18,
                  color: secondaryTextColor,
                ),
                tooltip: isRead ? 'Mark as unread' : 'Mark as read',
                constraints:
                    const BoxConstraints(minWidth: 34, minHeight: 34),
                padding: EdgeInsets.zero,
                visualDensity: VisualDensity.compact,
                onPressed: () => _setDocsRead([docId], !isRead),
              ),
              if (!(isPending && !isCaregiverViewer))
                IconButton(
                  icon: const Icon(
                    Icons.delete_outline_rounded,
                    size: 18,
                    color: Color(0xFFEF4444),
                  ),
                  tooltip: 'Delete notification',
                  constraints:
                      const BoxConstraints(minWidth: 34, minHeight: 34),
                  padding: EdgeInsets.zero,
                  visualDensity: VisualDensity.compact,
                  onPressed: _deletingDocIds.contains(docId)
                      ? null
                      : () => _deleteDocs([docId]),
                ),
            ],
          ),
          // Action Buttons: ONLY for Patient receiving an incoming pending request
          if (isPending && !isCaregiverViewer) ...[
            const SizedBox(height: 14),
            Row(
              children: [
                Expanded(
                  child: OutlinedButton(
                    onPressed: () => _handleDeclinePairing(docId, data),
                    style: OutlinedButton.styleFrom(
                      foregroundColor: const Color(0xFFEF4444),
                      side: BorderSide(
                          color:
                              const Color(0xFFEF4444).withValues(alpha: 0.5)),
                      shape: RoundedRectangleBorder(
                          borderRadius: BorderRadius.circular(14)),
                      padding: const EdgeInsets.symmetric(vertical: 12),
                    ),
                    child: const Text('Decline',
                        style: TextStyle(
                            fontWeight: FontWeight.bold, fontSize: 13)),
                  ),
                ),
                const SizedBox(width: 12),
                Expanded(
                  child: ElevatedButton(
                    onPressed: () => _handleAcceptPairing(docId, data),
                    style: ElevatedButton.styleFrom(
                      backgroundColor: emerald,
                      foregroundColor: Colors.white,
                      elevation: 0,
                      shape: RoundedRectangleBorder(
                          borderRadius: BorderRadius.circular(14)),
                      padding: const EdgeInsets.symmetric(vertical: 12),
                    ),
                    child: const Text('Accept',
                        style: TextStyle(
                            fontWeight: FontWeight.bold, fontSize: 13)),
                  ),
                ),
              ],
            ),
          ],
          // Caregiver Outgoing Status Banner: informative waiting state, NEVER Accept/Decline
          if (isPending && isCaregiverViewer) ...[
            const SizedBox(height: 12),
            Container(
              padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
              decoration: BoxDecoration(
                color:
                    isDark ? const Color(0xFF2D251E) : const Color(0xFFFFFBEB),
                borderRadius: BorderRadius.circular(12),
                border: Border.all(
                    color: const Color(0xFFF59E0B).withValues(alpha: 0.3)),
              ),
              child: Row(
                children: [
                  const Icon(LucideIcons.clock,
                      size: 16, color: Color(0xFFD97706)),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Text(
                      'Waiting for $displayName to approve on their SmartDose app.',
                      style: const TextStyle(
                          fontSize: 12,
                          fontWeight: FontWeight.w600,
                          color: Color(0xFFB45309)),
                    ),
                  ),
                ],
              ),
            ),
          ],
        ],
      ),
    );
  }
}
