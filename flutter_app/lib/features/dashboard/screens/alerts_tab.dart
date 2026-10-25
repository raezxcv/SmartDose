import 'package:flutter/material.dart';
import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:firebase_auth/firebase_auth.dart';
import 'package:intl/intl.dart';
import 'package:lucide_icons_flutter/lucide_icons.dart';
import 'package:smartdose/shared/widgets/app_avatar.dart';
import 'package:smartdose/features/pairing/services/pairing_service.dart';

class PatientAlertsTab extends StatefulWidget {
  final VoidCallback? onMarkAllRead;
  final bool showAppBar;
  final String? patientUid;

  const PatientAlertsTab({
    super.key,
    this.onMarkAllRead,
    this.showAppBar = true,
    this.patientUid,
  });

  @override
  State<PatientAlertsTab> createState() => _PatientAlertsTabState();
}

class _PatientAlertsTabState extends State<PatientAlertsTab> {
  String? get _uid => widget.patientUid ?? FirebaseAuth.instance.currentUser?.uid;

  Stream<QuerySnapshot<Map<String, dynamic>>>? get _notificationsStream {
    final uid = _uid;
    if (uid == null) return null;
    return FirebaseFirestore.instance
        .collection('notifications')
        .doc(uid)
        .collection('items')
        .orderBy('createdAt', descending: true)
        .snapshots();
  }

  Future<void> _handleAcceptPairing(String docId, Map<String, dynamic> notifData) async {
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
        throw Exception('Pairing request record not found or already processed.');
      }

      final reqDoc = await FirebaseFirestore.instance.collection('pairing_requests').doc(reqId).get();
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
            content: Text('Failed to accept request: ${e.toString().replaceAll('Exception: ', '')}'),
            backgroundColor: const Color(0xFFEF4444),
          ),
        );
      }
    }
  }

  Future<void> _handleDeclinePairing(String docId, Map<String, dynamic> notifData) async {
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
        await pairingService.rejectPairingRequest(reqId, caregiverUid: notifData['caregiverUid']);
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

  Future<void> _markSingleRead(String docId) async {
    final uid = _uid;
    if (uid == null) return;
    await FirebaseFirestore.instance
        .collection('notifications')
        .doc(uid)
        .collection('items')
        .doc(docId)
        .update({'isRead': true});
  }

  Future<void> _markAllReadInternal() async {
    if (widget.onMarkAllRead != null) {
      widget.onMarkAllRead!();
      return;
    }
    final uid = _uid;
    if (uid == null) return;
    final batch = FirebaseFirestore.instance.batch();
    final unreadDocs = await FirebaseFirestore.instance
        .collection('notifications')
        .doc(uid)
        .collection('items')
        .where('isRead', isEqualTo: false)
        .get();

    for (var doc in unreadDocs.docs) {
      batch.update(doc.reference, {'isRead': true});
    }
    await batch.commit();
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
    if (diff.inDays == 1) return 'Yesterday, ${DateFormat('hh:mm a').format(dt)}';
    if (diff.inDays < 7) return '${diff.inDays} days ago';
    return DateFormat('MMM d, hh:mm a').format(dt);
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
        final docs = snapshot.data?.docs ?? [];
        final unreadCount = docs.where((d) => !(d.data()['isRead'] as bool? ?? false)).length;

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
                        style: TextStyle(fontSize: 15, color: secondaryTextColor),
                      ),
                    ],
                  ),
                  if (unreadCount > 0)
                    GestureDetector(
                      onTap: _markAllReadInternal,
                      child: const Text(
                        'Mark all read',
                        style: TextStyle(fontSize: 14, fontWeight: FontWeight.bold, color: Color(0xFF00A36C)),
                      ),
                    ),
                ],
              ),
              const SizedBox(height: 20),
              if (docs.isEmpty)
                Container(
                  width: double.infinity,
                  padding: const EdgeInsets.all(40),
                  decoration: BoxDecoration(color: cardBgColor, borderRadius: BorderRadius.circular(24)),
                  child: Column(
                    children: [
                      Icon(LucideIcons.bell, size: 48, color: secondaryTextColor.withValues(alpha: 0.4)),
                      const SizedBox(height: 16),
                      Text('No notifications yet',
                          style: TextStyle(fontSize: 18, fontWeight: FontWeight.bold, color: primaryTextColor)),
                      const SizedBox(height: 8),
                      Text('Dispensing events, missed doses, and low stock alerts will appear here.',
                          textAlign: TextAlign.center,
                          style: TextStyle(fontSize: 14, color: secondaryTextColor)),
                    ],
                  ),
                )
              else
                Column(
                  children: docs.map((doc) {
                    final data = doc.data();
                    final docId = doc.id;
                    final title = data['title'] as String? ?? 'Alert';
                    final body = data['body'] ?? data['desc'] ?? '';
                    final type = data['type'] as String? ?? 'info';
                    final isRead = data['isRead'] as bool? ?? false;
                    final createdAt = data['createdAt'];
                    final timeStr = _formatTimestamp(createdAt);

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
                      );
                    }

                    Color color;
                    Color bgColor;
                    IconData icon;

                    switch (type) {
                      case 'missed':
                        color = const Color(0xFFEF4444);
                        bgColor = isDark ? const Color(0xFF7F1D1D) : const Color(0xFFFEE2E2);
                        icon = LucideIcons.xCircle;
                        break;
                      case 'stock':
                        color = const Color(0xFFF59E0B);
                        bgColor = isDark ? const Color(0xFF78350F) : const Color(0xFFFEF3C7);
                        icon = LucideIcons.package;
                        break;
                      case 'device':
                        color = const Color(0xFF10B981);
                        bgColor = isDark ? const Color(0xFF064E3B) : const Color(0xFFD1FAE5);
                        icon = LucideIcons.wifi;
                        break;
                      case 'emergency':
                        color = const Color(0xFFEF4444);
                        bgColor = isDark ? const Color(0xFF7F1D1D) : const Color(0xFFFEE2E2);
                        icon = LucideIcons.siren;
                        break;
                      case 'taken':
                        color = const Color(0xFF10B981);
                        bgColor = isDark ? const Color(0xFF064E3B) : const Color(0xFFD1FAE5);
                        icon = LucideIcons.checkCircle;
                        break;
                      default: // 'ready', 'info', etc.
                        color = const Color(0xFF10B981);
                        bgColor = isDark ? const Color(0xFF064E3B) : const Color(0xFFD1FAE5);
                        icon = LucideIcons.bell;
                    }

                    final unreadCardBg = isDark ? const Color(0xFF1E293B) : const Color(0xFFF0FDF9);
                    final readCardBg = isDark ? const Color(0xFF1E293B) : Colors.white;

                    return GestureDetector(
                      onTap: () {
                        if (!isRead) _markSingleRead(docId);
                      },
                      child: AnimatedContainer(
                        duration: const Duration(milliseconds: 200),
                        margin: const EdgeInsets.only(bottom: 14),
                        padding: const EdgeInsets.all(18),
                        decoration: BoxDecoration(
                          color: isRead ? readCardBg : unreadCardBg,
                          borderRadius: BorderRadius.circular(24),
                          border: Border.all(
                            color: isRead ? theme.dividerColor : const Color(0xFF00A36C).withValues(alpha: 0.5),
                            width: isRead ? 1 : 1.5,
                          ),
                          boxShadow: [
                            BoxShadow(
                              color: Colors.black.withValues(alpha: isDark ? 0.2 : 0.03),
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
                              decoration: BoxDecoration(color: bgColor, shape: BoxShape.circle),
                              child: Icon(icon, color: color, size: 22),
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
                                          title,
                                          style: TextStyle(
                                            fontSize: 16,
                                            fontWeight: isRead ? FontWeight.w600 : FontWeight.bold,
                                            color: primaryTextColor,
                                          ),
                                        ),
                                      ),
                                      if (!isRead)
                                        Container(
                                          padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                                          decoration: BoxDecoration(
                                            color: isDark ? const Color(0xFF064E3B) : const Color(0xFFD1FAE5),
                                            borderRadius: BorderRadius.circular(10),
                                          ),
                                          child: const Text(
                                            'New',
                                            style: TextStyle(fontSize: 11, fontWeight: FontWeight.bold, color: Color(0xFF00A36C)),
                                          ),
                                        ),
                                    ],
                                  ),
                                  if (body.isNotEmpty) ...[
                                    const SizedBox(height: 6),
                                    Text(
                                      body,
                                      style: TextStyle(fontSize: 13, height: 1.4, color: secondaryTextColor),
                                    ),
                                  ],
                                  const SizedBox(height: 8),
                                  Text(
                                    timeStr,
                                    style: TextStyle(fontSize: 12, fontWeight: FontWeight.w500, color: secondaryTextColor.withValues(alpha: 0.8)),
                                  ),
                                ],
                              ),
                            ),
                          ],
                        ),
                      ),
                    );
                  }).toList(),
                ),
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
          style: TextStyle(color: primaryTextColor, fontWeight: FontWeight.bold, fontSize: 18),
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
  }) {
    final currentUid = FirebaseAuth.instance.currentUser?.uid;
    final caregiverUid = data['caregiverUid'] as String?;
    final patientUid = data['patientUid'] as String?;

    // Determine whether the viewer is the caregiver requester or the patient recipient
    final bool isCaregiverViewer = (currentUid != null && currentUid == caregiverUid) ||
        (patientUid != null && currentUid != null && currentUid != patientUid) ||
        (widget.patientUid != null && currentUid != null && widget.patientUid != currentUid);

    final status = (data['status'] as String? ?? 'pending').toLowerCase();

    // Check expiration: marked expired or pending older than 24 hours
    bool isExpired = status == 'expired';
    if (status == 'pending') {
      final exp = data['expiresAt'];
      if (exp is Timestamp && exp.toDate().isBefore(DateTime.now())) {
        isExpired = true;
      } else {
        final reqAt = data['requestedAt'] ?? data['createdAt'];
        if (reqAt is Timestamp && DateTime.now().difference(reqAt.toDate()).inHours >= 24) {
          isExpired = true;
        }
      }
    }

    final isPending = status == 'pending' && !isExpired;
    final isApproved = status == 'approved' || status == 'active' || status == 'accepted';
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
          color: isPending ? emerald.withValues(alpha: 0.6) : Colors.grey.withValues(alpha: 0.2),
          width: isPending ? 2 : 1,
        ),
        boxShadow: [
          BoxShadow(
            color: (isPending ? emerald : Colors.black).withValues(alpha: isDark ? 0.2 : 0.05),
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
                              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                              decoration: BoxDecoration(
                                color: isDark ? const Color(0xFF2D251E) : const Color(0xFFFEF3C7),
                                borderRadius: BorderRadius.circular(10),
                              ),
                              child: const Text(
                                'Request Sent',
                                style: TextStyle(fontSize: 11, fontWeight: FontWeight.bold, color: Color(0xFFD97706)),
                              ),
                            )
                          else if (isApproved)
                            Container(
                              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                              decoration: BoxDecoration(
                                color: const Color(0xFF10B981).withValues(alpha: 0.15),
                                borderRadius: BorderRadius.circular(10),
                              ),
                              child: const Text(
                                'Connected',
                                style: TextStyle(fontSize: 11, fontWeight: FontWeight.bold, color: Color(0xFF10B981)),
                              ),
                            )
                          else if (isExpired)
                            Container(
                              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                              decoration: BoxDecoration(
                                color: Colors.grey.withValues(alpha: 0.2),
                                borderRadius: BorderRadius.circular(10),
                              ),
                              child: Text(
                                'Request Expired',
                                style: TextStyle(fontSize: 11, fontWeight: FontWeight.bold, color: secondaryTextColor),
                              ),
                            )
                          else if (isRejected)
                            Container(
                              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                              decoration: BoxDecoration(
                                color: const Color(0xFFEF4444).withValues(alpha: 0.15),
                                borderRadius: BorderRadius.circular(10),
                              ),
                              child: const Text(
                                'Declined',
                                style: TextStyle(fontSize: 11, fontWeight: FontWeight.bold, color: Color(0xFFEF4444)),
                              ),
                            )
                          else if (isUnlinked)
                            Container(
                              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                              decoration: BoxDecoration(
                                color: Colors.grey.withValues(alpha: 0.2),
                                borderRadius: BorderRadius.circular(10),
                              ),
                              child: Text(
                                'Not Connected',
                                style: TextStyle(fontSize: 11, fontWeight: FontWeight.bold, color: secondaryTextColor),
                              ),
                            ),
                        ] else ...[
                          if (isPending)
                            Container(
                              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                              decoration: BoxDecoration(
                                color: isDark ? const Color(0xFF1E2D25) : const Color(0xFFE8F8F0),
                                borderRadius: BorderRadius.circular(10),
                              ),
                              child: const Text(
                                'Action Required',
                                style: TextStyle(fontSize: 11, fontWeight: FontWeight.bold, color: emerald),
                              ),
                            )
                          else if (isApproved)
                            Container(
                              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                              decoration: BoxDecoration(
                                color: const Color(0xFF10B981).withValues(alpha: 0.15),
                                borderRadius: BorderRadius.circular(10),
                              ),
                              child: const Text(
                                'Connected',
                                style: TextStyle(fontSize: 11, fontWeight: FontWeight.bold, color: Color(0xFF10B981)),
                              ),
                            )
                          else if (isExpired)
                            Container(
                              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                              decoration: BoxDecoration(
                                color: Colors.grey.withValues(alpha: 0.2),
                                borderRadius: BorderRadius.circular(10),
                              ),
                              child: Text(
                                'Request Expired',
                                style: TextStyle(fontSize: 11, fontWeight: FontWeight.bold, color: secondaryTextColor),
                              ),
                            )
                          else if (isRejected)
                            Container(
                              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                              decoration: BoxDecoration(
                                color: Colors.grey.withValues(alpha: 0.2),
                                borderRadius: BorderRadius.circular(10),
                              ),
                              child: Text(
                                'Declined',
                                style: TextStyle(fontSize: 11, fontWeight: FontWeight.bold, color: secondaryTextColor),
                              ),
                            )
                          else if (isUnlinked)
                            Container(
                              padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                              decoration: BoxDecoration(
                                color: Colors.grey.withValues(alpha: 0.2),
                                borderRadius: BorderRadius.circular(10),
                              ),
                              child: Text(
                                'Not Connected',
                                style: TextStyle(fontSize: 11, fontWeight: FontWeight.bold, color: secondaryTextColor),
                              ),
                            ),
                        ],
                      ],
                    ),
                    const SizedBox(height: 3),
                    Text(
                      relationship,
                      style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: emerald),
                    ),
                  ],
                ),
              ),
            ],
          ),
          const SizedBox(height: 12),
          Text(
            body,
            style: TextStyle(fontSize: 13, height: 1.4, color: secondaryTextColor),
          ),
          const SizedBox(height: 8),
          Text(
            timeStr,
            style: TextStyle(fontSize: 12, fontWeight: FontWeight.w500, color: secondaryTextColor.withValues(alpha: 0.7)),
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
                      side: BorderSide(color: const Color(0xFFEF4444).withValues(alpha: 0.5)),
                      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
                      padding: const EdgeInsets.symmetric(vertical: 12),
                    ),
                    child: const Text('Decline', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 13)),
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
                      shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(14)),
                      padding: const EdgeInsets.symmetric(vertical: 12),
                    ),
                    child: const Text('Accept', style: TextStyle(fontWeight: FontWeight.bold, fontSize: 13)),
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
                color: isDark ? const Color(0xFF2D251E) : const Color(0xFFFFFBEB),
                borderRadius: BorderRadius.circular(12),
                border: Border.all(color: const Color(0xFFF59E0B).withValues(alpha: 0.3)),
              ),
              child: Row(
                children: [
                  const Icon(LucideIcons.clock, size: 16, color: Color(0xFFD97706)),
                  const SizedBox(width: 8),
                  Expanded(
                    child: Text(
                      'Waiting for $displayName to approve on their SmartDose app.',
                      style: const TextStyle(fontSize: 12, fontWeight: FontWeight.w600, color: Color(0xFFB45309)),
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
