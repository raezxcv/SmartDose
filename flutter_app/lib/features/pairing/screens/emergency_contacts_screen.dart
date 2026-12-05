import 'package:flutter/material.dart';
import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:firebase_auth/firebase_auth.dart';
import 'package:lucide_icons_flutter/lucide_icons.dart';
import '../services/pairing_service.dart';
import '../services/pairing_streams.dart';
import 'package:smartdose/shared/widgets/app_avatar.dart';

class EmergencyContactsScreen extends StatefulWidget {
  final bool isCaregiver;
  final String? patientUid;
  final FirebaseFirestore? firestore;
  final PairingService? pairingService;
  final String? Function()? currentUserUid;
  final Duration loadTimeout;
  const EmergencyContactsScreen(
      {super.key,
      this.isCaregiver = false,
      this.patientUid,
      this.firestore,
      this.pairingService,
      this.currentUserUid,
      this.loadTimeout = const Duration(seconds: 12)});

  @override
  State<EmergencyContactsScreen> createState() =>
      _EmergencyContactsScreenState();
}

class _EmergencyContactsScreenState extends State<EmergencyContactsScreen> {
  late final PairingService _pairingService;
  FirebaseFirestore get _db => widget.firestore ?? FirebaseFirestore.instance;
  Stream<List<Map<String, dynamic>>>? _caregiversStream;
  Stream<QuerySnapshot<Map<String, dynamic>>>? _contactsStream;

  static String? _normalizePhone(String raw) {
    final number = raw.trim().replaceAll(RegExp(r'[\s()\-]'), '');
    return RegExp(r'^\+?[0-9]{8,15}$').hasMatch(number) ? number : null;
  }

  String? get _actorUid => widget.currentUserUid != null
      ? widget.currentUserUid!()
      : FirebaseAuth.instance.currentUser?.uid;

  String? get _targetUid {
    final patient = widget.patientUid?.trim();
    if (patient != null && patient.isNotEmpty) return patient;
    if (widget.isCaregiver) return null;
    return _actorUid;
  }

  @override
  void initState() {
    super.initState();
    _pairingService =
        widget.pairingService ?? PairingService(firestore: widget.firestore);
    _initStreams();
  }

  @override
  void didUpdateWidget(EmergencyContactsScreen oldWidget) {
    super.didUpdateWidget(oldWidget);
    if (oldWidget.patientUid != widget.patientUid ||
        oldWidget.isCaregiver != widget.isCaregiver) {
      _initStreams();
    }
  }

  void _initStreams() {
    final uid = _targetUid;
    _caregiversStream = uid == null
        ? null
        : withPairingLoadDeadline(
            _pairingService.getConnectedCaregiversStream(uid),
            widget.loadTimeout);
    _contactsStream = uid == null
        ? null
        : withPairingLoadDeadline(
            _db
                .collection('contacts')
                .where('patientUid', isEqualTo: uid)
                .snapshots(),
            widget.loadTimeout);
  }

  Widget _loadError(String label) => Padding(
        padding: const EdgeInsets.all(20),
        child: Column(children: [
          Text(
              'Could not load $label. Check your connection and patient access.'),
          TextButton(
              onPressed: () => setState(_initStreams),
              child: const Text('Retry')),
        ]),
      );

  Widget _buildPinnedCaregiverCard(
    Map<String, dynamic> caregiver,
    ThemeData theme,
    bool isDark,
    Color cardBgColor,
    Color primaryTextColor,
    Color secondaryTextColor,
    Color emerald,
  ) {
    final name = caregiver['caregiverName'] as String? ?? 'Caregiver';
    final email = caregiver['caregiverEmail'] as String? ?? '';
    final rawPhone = (caregiver['caregiverPhone'] ?? caregiver['phone'] ?? '')
        .toString()
        .trim();
    final phone = rawPhone.contains('@') ? '' : rawPhone;
    final validPhone = _normalizePhone(phone) != null;
    final relationship =
        caregiver['relationship'] as String? ?? 'Primary Caregiver';
    final photo = caregiver['caregiverPhoto'] as String? ??
        caregiver['photoUrl'] as String?;

    return Container(
      margin: const EdgeInsets.only(bottom: 16),
      padding: const EdgeInsets.all(18),
      decoration: BoxDecoration(
        color: cardBgColor,
        borderRadius: BorderRadius.circular(24),
        border: Border.all(
          color: emerald.withValues(alpha: 0.4),
          width: 1.5,
        ),
        boxShadow: [
          BoxShadow(
            color: emerald.withValues(alpha: isDark ? 0.15 : 0.08),
            blurRadius: 16,
            offset: const Offset(0, 4),
          ),
        ],
      ),
      child: Column(
        crossAxisAlignment: CrossAxisAlignment.start,
        children: [
          Wrap(
            spacing: 8,
            runSpacing: 8,
            children: [
              Container(
                padding:
                    const EdgeInsets.symmetric(horizontal: 10, vertical: 4),
                decoration: BoxDecoration(
                  color: isDark
                      ? const Color(0xFF1E2D25)
                      : const Color(0xFFE8F8F0),
                  borderRadius: BorderRadius.circular(12),
                  border: Border.all(color: emerald.withValues(alpha: 0.3)),
                ),
                child: Row(
                  mainAxisSize: MainAxisSize.min,
                  children: [
                    Icon(LucideIcons.shieldCheck, color: emerald, size: 13),
                    const SizedBox(width: 5),
                    Text(
                      widget.isCaregiver
                          ? 'YOUR SOS NUMBER'
                          : 'PRIMARY SOS CONTACT',
                      style: TextStyle(
                        fontSize: 10.5,
                        fontWeight: FontWeight.w800,
                        color: emerald,
                        letterSpacing: 0.5,
                      ),
                    ),
                  ],
                ),
              ),
              Container(
                padding: const EdgeInsets.symmetric(horizontal: 8, vertical: 3),
                decoration: BoxDecoration(
                  color: const Color(0xFF10B981).withValues(alpha: 0.12),
                  borderRadius: BorderRadius.circular(8),
                ),
                child: const Row(
                  children: [
                    Icon(Icons.link_rounded,
                        size: 12, color: Color(0xFF10B981)),
                    SizedBox(width: 3),
                    Text(
                      'Linked',
                      style: TextStyle(
                          fontSize: 11,
                          fontWeight: FontWeight.bold,
                          color: Color(0xFF10B981)),
                    ),
                  ],
                ),
              ),
            ],
          ),
          const SizedBox(height: 14),
          Row(
            children: [
              AppAvatar(
                name: name,
                photoUrl: photo,
                radius: 26,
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
                        color: primaryTextColor,
                      ),
                      maxLines: 1,
                      overflow: TextOverflow.ellipsis,
                    ),
                    const SizedBox(height: 2),
                    Text(
                      relationship,
                      style: TextStyle(
                        fontSize: 12,
                        fontWeight: FontWeight.w600,
                        color: emerald,
                      ),
                    ),
                    const SizedBox(height: 3),
                    Row(
                      children: [
                        Icon(Icons.phone_outlined,
                            size: 13, color: secondaryTextColor),
                        const SizedBox(width: 4),
                        Expanded(
                          child: Text(
                            phone.isNotEmpty
                                ? phone
                                : 'No phone number available',
                            style: TextStyle(
                              fontSize: 12,
                              color: secondaryTextColor,
                              fontStyle: phone.isEmpty
                                  ? FontStyle.italic
                                  : FontStyle.normal,
                            ),
                          ),
                        ),
                      ],
                    ),
                    if (email.isNotEmpty) ...[
                      const SizedBox(height: 3),
                      Row(
                        children: [
                          Icon(Icons.mail_outline_rounded,
                              size: 13, color: secondaryTextColor),
                          const SizedBox(width: 4),
                          Expanded(
                            child: Text(
                              email,
                              style: TextStyle(
                                  fontSize: 12, color: secondaryTextColor),
                              maxLines: 1,
                              overflow: TextOverflow.ellipsis,
                            ),
                          ),
                        ],
                      ),
                    ],
                  ],
                ),
              ),
              if (validPhone)
                IconButton(
                  icon: Icon(LucideIcons.send, size: 18, color: emerald),
                  tooltip: 'Send Test SMS',
                  onPressed: () => _sendTestSms({
                    'name': name,
                    'phone': phone,
                    'relationship': relationship,
                  }),
                ),
              if (widget.isCaregiver && caregiver['contactId'] is String)
                IconButton(
                  icon: Icon(Icons.edit_outlined, size: 18, color: emerald),
                  tooltip: 'Edit SOS contact',
                  onPressed: () => _showAddContactDialog(existingContact: {
                    'id': caregiver['contactId'],
                    'caregiverUid': caregiver['caregiverUid'],
                    'name': name,
                    'phone': phone,
                    'relationship': relationship,
                  }),
                ),
            ],
          ),
          const SizedBox(height: 10),
          Container(
            width: double.infinity,
            padding: const EdgeInsets.symmetric(horizontal: 12, vertical: 8),
            decoration: BoxDecoration(
              color: isDark ? const Color(0xFF131D18) : const Color(0xFFF0FDF4),
              borderRadius: BorderRadius.circular(12),
            ),
            child: Row(
              children: [
                Icon(LucideIcons.info,
                    size: 14, color: emerald.withValues(alpha: 0.8)),
                const SizedBox(width: 8),
                Expanded(
                  child: Text(
                    validPhone
                        ? 'The dispenser can send SMS alerts to this saved number when alerts are enabled.'
                        : 'Invalid SOS number. Edit this contact before sending alerts.',
                    style: TextStyle(
                      fontSize: 11,
                      color: isDark
                          ? const Color(0xFFA7F3D0)
                          : const Color(0xFF065F46),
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

  Future<void> _showAddContactDialog(
      {Map<String, dynamic>? existingContact}) async {
    final uid = _targetUid;
    if (uid == null || !widget.isCaregiver) return;
    final contactRef =
        _db.collection('contacts').doc(existingContact?['id'] as String?);

    String relationship = existingContact?['relationship'] ?? 'Caregiver';
    bool isSaving = false;
    String? phoneError;

    await showModalBottomSheet(
      context: context,
      isScrollControlled: true,
      backgroundColor: Colors.transparent,
      builder: (ctx) => _ContactFormControllers(
        initialName: existingContact?['name'] ?? '',
        initialPhone: existingContact?['phone'] ?? '',
        builder: (ctx, nameCtrl, phoneCtrl) => StatefulBuilder(
          builder: (ctx, setSheetState) {
            final theme = Theme.of(ctx);
            final isDark = theme.brightness == Brightness.dark;
            final sheetBg = theme.cardTheme.color ?? theme.colorScheme.surface;
            final primaryTextColor = theme.colorScheme.onSurface;
            const emerald = Color(0xFF00A36C);

            return Padding(
              padding:
                  EdgeInsets.only(bottom: MediaQuery.of(ctx).viewInsets.bottom),
              child: Container(
                decoration: BoxDecoration(
                  color: sheetBg,
                  borderRadius:
                      const BorderRadius.vertical(top: Radius.circular(28)),
                ),
                padding: const EdgeInsets.fromLTRB(24, 16, 24, 32),
                child: SingleChildScrollView(
                  child: Column(
                    mainAxisSize: MainAxisSize.min,
                    crossAxisAlignment: CrossAxisAlignment.start,
                    children: [
                      // Handle
                      Center(
                        child: Container(
                          width: 40,
                          height: 4,
                          decoration: BoxDecoration(
                            color: primaryTextColor.withValues(alpha: 0.15),
                            borderRadius: BorderRadius.circular(2),
                          ),
                        ),
                      ),
                      const SizedBox(height: 20),
                      Row(
                        children: [
                          Container(
                            width: 44,
                            height: 44,
                            decoration: BoxDecoration(
                              color: isDark
                                  ? const Color(0xFF1E2D25)
                                  : const Color(0xFFE8F8F0),
                              shape: BoxShape.circle,
                            ),
                            child: const Icon(LucideIcons.userPlus,
                                color: emerald, size: 22),
                          ),
                          const SizedBox(width: 14),
                          Expanded(
                              child: Column(
                            crossAxisAlignment: CrossAxisAlignment.start,
                            children: [
                              Text(
                                existingContact != null
                                    ? 'Edit Emergency Contact'
                                    : 'Add Emergency Contact',
                                style: TextStyle(
                                  fontSize: 18,
                                  fontWeight: FontWeight.bold,
                                  color: primaryTextColor,
                                ),
                              ),
                              Text(
                                'SIM800L module will send SMS to this contact',
                                style: TextStyle(
                                  fontSize: 12,
                                  color:
                                      primaryTextColor.withValues(alpha: 0.6),
                                ),
                              ),
                            ],
                          )),
                        ],
                      ),
                      const SizedBox(height: 24),
                      Text(
                        'Contact Name',
                        style: TextStyle(
                          fontSize: 13,
                          fontWeight: FontWeight.w600,
                          color: primaryTextColor.withValues(alpha: 0.8),
                        ),
                      ),
                      const SizedBox(height: 6),
                      TextField(
                        controller: nameCtrl,
                        style: TextStyle(color: primaryTextColor),
                        decoration: InputDecoration(
                          hintText: 'e.g. Dr. Sarah Jenkins or Mom',
                          filled: true,
                          fillColor: isDark
                              ? const Color(0xFF1E2D25)
                              : const Color(0xFFF8FAFC),
                          border: OutlineInputBorder(
                            borderRadius: BorderRadius.circular(16),
                            borderSide: BorderSide.none,
                          ),
                        ),
                      ),
                      const SizedBox(height: 16),
                      Text(
                        'Phone Number (SIM800L Target)',
                        style: TextStyle(
                          fontSize: 13,
                          fontWeight: FontWeight.w600,
                          color: primaryTextColor.withValues(alpha: 0.8),
                        ),
                      ),
                      const SizedBox(height: 6),
                      TextField(
                        controller: phoneCtrl,
                        keyboardType: TextInputType.phone,
                        onChanged: (_) {
                          if (phoneError != null) {
                            setSheetState(() => phoneError = null);
                          }
                        },
                        style: TextStyle(color: primaryTextColor),
                        decoration: InputDecoration(
                          errorText: phoneError,
                          hintText: 'e.g. +63XXXXXXXXXX',
                          filled: true,
                          fillColor: isDark
                              ? const Color(0xFF1E2D25)
                              : const Color(0xFFF8FAFC),
                          border: OutlineInputBorder(
                            borderRadius: BorderRadius.circular(16),
                            borderSide: BorderSide.none,
                          ),
                        ),
                      ),
                      const SizedBox(height: 16),
                      Text(
                        'Relationship',
                        style: TextStyle(
                          fontSize: 13,
                          fontWeight: FontWeight.w600,
                          color: primaryTextColor.withValues(alpha: 0.8),
                        ),
                      ),
                      const SizedBox(height: 8),
                      Wrap(
                        spacing: 8,
                        runSpacing: 8,
                        children: [
                          'Primary Caregiver',
                          'Family Member',
                          'Doctor / Nurse',
                          'Friend'
                        ].map((rel) {
                          final isSel = relationship == rel;
                          return ChoiceChip(
                            label: Text(rel),
                            selected: isSel,
                            onSelected: (_) {
                              setSheetState(() => relationship = rel);
                            },
                            selectedColor: emerald,
                            labelStyle: TextStyle(
                              color: isSel ? Colors.white : primaryTextColor,
                              fontWeight:
                                  isSel ? FontWeight.bold : FontWeight.normal,
                            ),
                            backgroundColor: isDark
                                ? const Color(0xFF1E2D25)
                                : const Color(0xFFF1F5F9),
                            shape: RoundedRectangleBorder(
                              borderRadius: BorderRadius.circular(16),
                              side: BorderSide.none,
                            ),
                          );
                        }).toList(),
                      ),
                      const SizedBox(height: 28),
                      GestureDetector(
                        onTap: isSaving
                            ? null
                            : () async {
                                final name = nameCtrl.text.trim();
                                final rawPhone = phoneCtrl.text.trim();
                                if (name.isEmpty || rawPhone.isEmpty) {
                                  ScaffoldMessenger.of(ctx).showSnackBar(
                                    const SnackBar(
                                        content: Text(
                                            'Please enter both name and phone number')),
                                  );
                                  return;
                                }
                                final phone = _normalizePhone(rawPhone);
                                if (phone == null) {
                                  setSheetState(() => phoneError =
                                      'Enter a valid phone number (8 to 15 digits).');
                                  return;
                                }
                                if (!mounted || uid != _targetUid) return;

                                setSheetState(() => isSaving = true);
                                try {
                                  final contactData = {
                                    'name': name,
                                    'phone': phone,
                                    'relationship': relationship,
                                    'patientUid': uid,
                                    'updatedAt': FieldValue.serverTimestamp(),
                                  };

                                  if (existingContact != null &&
                                      existingContact['id'] != null) {
                                    await contactRef
                                        .update(contactData)
                                        .timeout(widget.loadTimeout);
                                    final linkedCaregiverUid =
                                        existingContact['caregiverUid']
                                            as String?;
                                    if (linkedCaregiverUid != null &&
                                        linkedCaregiverUid == _actorUid) {
                                      try {
                                        await _db
                                            .collection('users')
                                            .doc(linkedCaregiverUid)
                                            .update({
                                          'phone': phone,
                                          'updatedAt':
                                              FieldValue.serverTimestamp(),
                                        }).timeout(widget.loadTimeout);
                                      } catch (_) {}
                                    }
                                  } else {
                                    contactData['createdAt'] =
                                        FieldValue.serverTimestamp();
                                    await contactRef
                                        .set(contactData)
                                        .timeout(widget.loadTimeout);
                                  }

                                  if (ctx.mounted) {
                                    Navigator.pop(ctx);
                                  }
                                  if (mounted) {
                                    ScaffoldMessenger.of(context).showSnackBar(
                                      SnackBar(
                                        content: Text(existingContact != null
                                            ? 'Contact updated'
                                            : 'Contact added successfully'),
                                        backgroundColor: emerald,
                                      ),
                                    );
                                  }
                                } catch (e) {
                                  if (ctx.mounted) {
                                    setSheetState(() => isSaving = false);
                                  }
                                  if (mounted) {
                                    ScaffoldMessenger.of(context).showSnackBar(
                                      SnackBar(
                                        content:
                                            Text('Error saving contact: $e'),
                                        backgroundColor: Colors.red,
                                      ),
                                    );
                                  }
                                }
                              },
                        child: Container(
                          width: double.infinity,
                          height: 52,
                          decoration: BoxDecoration(
                            gradient: const LinearGradient(
                              colors: [Color(0xFF00A36C), Color(0xFF00C882)],
                            ),
                            borderRadius: BorderRadius.circular(26),
                            boxShadow: [
                              BoxShadow(
                                color: emerald.withValues(alpha: 0.3),
                                blurRadius: 12,
                                offset: const Offset(0, 4),
                              ),
                            ],
                          ),
                          child: Center(
                            child: isSaving
                                ? const SizedBox(
                                    width: 20,
                                    height: 20,
                                    child: CircularProgressIndicator(
                                        strokeWidth: 2, color: Colors.white),
                                  )
                                : Text(
                                    existingContact != null
                                        ? 'Update Contact'
                                        : 'Save Contact',
                                    style: const TextStyle(
                                      fontSize: 16,
                                      fontWeight: FontWeight.bold,
                                      color: Colors.white,
                                    ),
                                  ),
                          ),
                        ),
                      ),
                    ],
                  ),
                ),
              ),
            );
          },
        ),
      ),
    );
  }

  Future<void> _sendTestSms(Map<String, dynamic> contact) async {
    final uid = _targetUid;
    if (uid == null) return;

    final phone = _normalizePhone(contact['phone'] as String? ?? '');
    final name = contact['name'] as String? ?? 'Caregiver';

    if (phone == null) {
      ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
          content:
              Text('Enter a valid phone number before sending a test SMS.')));
      return;
    }

    try {
      final patient = await _db
          .collection('users')
          .doc(uid)
          .get(const GetOptions(source: Source.server))
          .timeout(widget.loadTimeout);
      if (!mounted || uid != _targetUid) return;
      final patientName = (patient.data()?['name'] ?? 'Patient').toString();
      await _db.collection('sms_queue').add({
        'patientUid': uid,
        'patientName': patientName,
        'to': phone,
        'contactName': name,
        'message':
            'SmartDose SIM800L Test: Emergency alert system active for $patientName.',
        'status': 'pending',
        'triggeredBy': 'manual_test',
        'createdAt': FieldValue.serverTimestamp(),
      }).timeout(widget.loadTimeout);

      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(
            content: Row(
              children: [
                const Icon(Icons.send_rounded, color: Colors.white, size: 18),
                const SizedBox(width: 10),
                Expanded(
                  child: Text('Test SMS queued for $name ($phone) via SIM800L'),
                ),
              ],
            ),
            backgroundColor: const Color(0xFF00A36C),
            behavior: SnackBarBehavior.floating,
            shape:
                RoundedRectangleBorder(borderRadius: BorderRadius.circular(16)),
          ),
        );
      }
    } catch (e) {
      if (mounted) {
        ScaffoldMessenger.of(context).showSnackBar(
          SnackBar(content: Text('Error queuing SMS: $e')),
        );
      }
    }
  }

  Future<void> _deleteContact(String contactId) async {
    final uid = _targetUid;
    if (uid == null || !widget.isCaregiver) return;
    final confirm = await showDialog<bool>(
      context: context,
      builder: (ctx) => AlertDialog(
        shape: RoundedRectangleBorder(borderRadius: BorderRadius.circular(20)),
        title: const Text('Remove Contact'),
        content: const Text(
            'Are you sure you want to remove this emergency contact?'),
        actions: [
          TextButton(
            onPressed: () => Navigator.pop(ctx, false),
            child: const Text('Cancel'),
          ),
          ElevatedButton(
            style: ElevatedButton.styleFrom(
              backgroundColor: const Color(0xFFEF4444),
              shape: RoundedRectangleBorder(
                  borderRadius: BorderRadius.circular(12)),
            ),
            onPressed: () => Navigator.pop(ctx, true),
            child: const Text('Remove', style: TextStyle(color: Colors.white)),
          ),
        ],
      ),
    );

    if (confirm == true && mounted && uid == _targetUid) {
      try {
        await _db
            .collection('contacts')
            .doc(contactId)
            .delete()
            .timeout(widget.loadTimeout);
        if (mounted) {
          ScaffoldMessenger.of(context).showSnackBar(
            const SnackBar(content: Text('Contact removed')),
          );
        }
      } catch (_) {
        if (mounted) {
          ScaffoldMessenger.of(context).showSnackBar(const SnackBar(
              content: Text(
                  'Could not remove contact. Check your connection and try again.')));
        }
      }
    }
  }

  @override
  Widget build(BuildContext context) {
    const emerald = Color(0xFF00A36C);
    final theme = Theme.of(context);
    final isDark = theme.brightness == Brightness.dark;
    final cardBgColor = theme.cardTheme.color ?? theme.colorScheme.surface;
    final primaryTextColor = theme.colorScheme.onSurface;
    final secondaryTextColor = primaryTextColor.withValues(alpha: 0.65);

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
          'Emergency Contacts',
          style: TextStyle(
              color: primaryTextColor,
              fontWeight: FontWeight.bold,
              fontSize: 18),
        ),
        actions: [
          GestureDetector(
            onTap: () => Navigator.pop(context),
            child: Container(
              width: 44,
              height: 44,
              margin: const EdgeInsets.only(right: 12),
              decoration: BoxDecoration(
                color: cardBgColor,
                shape: BoxShape.circle,
                boxShadow: [
                  BoxShadow(
                    color: Colors.black.withValues(alpha: isDark ? 0.2 : 0.04),
                    blurRadius: 10,
                  ),
                ],
              ),
              child: Icon(LucideIcons.bell, color: primaryTextColor, size: 20),
            ),
          ),
        ],
      ),
      body: SingleChildScrollView(
        padding: const EdgeInsets.symmetric(horizontal: 20, vertical: 16),
        child: Column(
          crossAxisAlignment: CrossAxisAlignment.start,
          children: [
            // Banner card introducing SIM800L hardware SMS
            Container(
              width: double.infinity,
              padding: const EdgeInsets.all(20),
              decoration: BoxDecoration(
                color:
                    isDark ? const Color(0xFF0D3B2E) : const Color(0xFFE6F7F0),
                borderRadius: BorderRadius.circular(24),
              ),
              child: Row(
                children: [
                  Container(
                    width: 50,
                    height: 50,
                    decoration: BoxDecoration(
                      color: Colors.white,
                      borderRadius: BorderRadius.circular(16),
                      boxShadow: [
                        BoxShadow(
                          color: emerald.withValues(alpha: 0.15),
                          blurRadius: 10,
                          offset: const Offset(0, 3),
                        ),
                      ],
                    ),
                    child:
                        const Icon(LucideIcons.radio, color: emerald, size: 26),
                  ),
                  const SizedBox(width: 16),
                  Expanded(
                    child: Column(
                      crossAxisAlignment: CrossAxisAlignment.start,
                      children: [
                        Text(
                          'SIM800L Hardware SMS',
                          style: TextStyle(
                            fontSize: 16,
                            fontWeight: FontWeight.w800,
                            color:
                                isDark ? Colors.white : const Color(0xFF0F172A),
                          ),
                        ),
                        const SizedBox(height: 4),
                        Text(
                          'SMS alerts are sent to linked caregivers. Other contacts remain available in this list.',
                          style: TextStyle(
                            fontSize: 12,
                            color: isDark
                                ? Colors.white.withValues(alpha: 0.75)
                                : const Color(0xFF475569),
                            height: 1.35,
                          ),
                        ),
                      ],
                    ),
                  ),
                ],
              ),
            ),

            const SizedBox(height: 24),

            Row(
              mainAxisAlignment: MainAxisAlignment.spaceBetween,
              children: [
                Expanded(
                  child: Text(
                    'Contact List',
                    style: TextStyle(
                      fontSize: 18,
                      fontWeight: FontWeight.bold,
                      color: primaryTextColor,
                    ),
                  ),
                ),
                if (widget.isCaregiver && _targetUid != null)
                  GestureDetector(
                    onTap: () => _showAddContactDialog(),
                    child: const Text(
                      '+ Add New',
                      style: TextStyle(
                        fontSize: 14,
                        fontWeight: FontWeight.bold,
                        color: emerald,
                      ),
                    ),
                  ),
              ],
            ),
            const SizedBox(height: 14),

            // Linked Caregiver + Contacts
            StreamBuilder<List<Map<String, dynamic>>>(
              stream: _caregiversStream,
              builder: (context, caregiverSnap) {
                if (_targetUid == null) {
                  return const Text(
                      'Connect to a patient first to view emergency contacts.');
                }
                final caregivers = caregiverSnap.data ?? [];
                final primaryCaregiver =
                    caregivers.isNotEmpty ? caregivers.first : null;

                return Column(
                  crossAxisAlignment: CrossAxisAlignment.start,
                  children: [
                    if (caregiverSnap.hasError) _loadError('linked caregiver'),
                    if (widget.isCaregiver &&
                        (primaryCaregiver?['patientName'] as String?)
                                ?.trim()
                                .isNotEmpty ==
                            true)
                      Padding(
                        padding: const EdgeInsets.only(bottom: 12),
                        child: Text(
                            'Patient: ${primaryCaregiver!['patientName']}',
                            style: TextStyle(
                                color: primaryTextColor,
                                fontWeight: FontWeight.w600)),
                      ),

                    // Custom Contacts Stream
                    StreamBuilder<QuerySnapshot<Map<String, dynamic>>>(
                      stream: _contactsStream,
                      builder: (context, snapshot) {
                        if (snapshot.hasError) {
                          return _loadError('emergency contacts');
                        }
                        if (snapshot.connectionState ==
                                ConnectionState.waiting &&
                            !snapshot.hasData) {
                          return const Padding(
                            padding: EdgeInsets.all(32),
                            child: Center(
                              child: CircularProgressIndicator(color: emerald),
                            ),
                          );
                        }

                        final allDocs = snapshot.data?.docs ?? [];
                        final targetUid = _targetUid;
                        final docs = allDocs.where((doc) {
                          final data = doc.data();
                          final pUid =
                              (data['patientUid'] ?? data['patientId'] ?? '')
                                  .toString();
                          if (targetUid == null) return false;
                          return pUid == targetUid;
                        }).toList();

                        final linkedCaregiverUid =
                            primaryCaregiver?['caregiverUid'];
                        final primaryMatches = docs
                            .where((doc) =>
                                linkedCaregiverUid != null &&
                                doc.data()['caregiverUid'] ==
                                    linkedCaregiverUid &&
                                doc.data()['isPrimary'] == true)
                            .toList();
                        final primaryContact = primaryMatches.isEmpty
                            ? null
                            : primaryMatches.first;

                        if (docs.isEmpty) {
                          if (primaryCaregiver != null) {
                            return Container(
                              width: double.infinity,
                              padding: const EdgeInsets.all(20),
                              decoration: BoxDecoration(
                                color: cardBgColor,
                                borderRadius: BorderRadius.circular(20),
                                border: Border.all(
                                  color: isDark
                                      ? const Color(0xFF27272A)
                                      : const Color(0xFFE2E8F0),
                                ),
                              ),
                              child: Row(
                                children: [
                                  Icon(LucideIcons.users,
                                      size: 20, color: secondaryTextColor),
                                  const SizedBox(width: 12),
                                  Expanded(
                                    child: Text(
                                      'SOS contact not configured',
                                      style: TextStyle(
                                        fontSize: 13,
                                        color: secondaryTextColor,
                                      ),
                                    ),
                                  ),
                                  if (widget.isCaregiver)
                                    TextButton(
                                      onPressed: () => _showAddContactDialog(),
                                      child: const Text('Add',
                                          style: TextStyle(
                                              fontWeight: FontWeight.bold,
                                              color: emerald)),
                                    ),
                                ],
                              ),
                            );
                          }

                          return Container(
                            width: double.infinity,
                            padding: const EdgeInsets.all(28),
                            decoration: BoxDecoration(
                              color: cardBgColor,
                              borderRadius: BorderRadius.circular(24),
                              boxShadow: [
                                BoxShadow(
                                  color: Colors.black
                                      .withValues(alpha: isDark ? 0.2 : 0.03),
                                  blurRadius: 12,
                                  offset: const Offset(0, 4),
                                ),
                              ],
                            ),
                            child: Column(
                              children: [
                                Container(
                                  width: 56,
                                  height: 56,
                                  decoration: BoxDecoration(
                                    color: isDark
                                        ? const Color(0xFF1E2D25)
                                        : const Color(0xFFE8F8F0),
                                    shape: BoxShape.circle,
                                  ),
                                  child: const Icon(LucideIcons.usersRound,
                                      color: emerald, size: 28),
                                ),
                                const SizedBox(height: 16),
                                Text(
                                  'No Emergency Contacts Yet',
                                  style: TextStyle(
                                    fontSize: 16,
                                    fontWeight: FontWeight.bold,
                                    color: primaryTextColor,
                                  ),
                                ),
                                const SizedBox(height: 6),
                                Text(
                                  'Add trusted caregivers or family members to receive direct SMS alerts from your SmartDose dispenser.',
                                  textAlign: TextAlign.center,
                                  style: TextStyle(
                                    fontSize: 13,
                                    color: secondaryTextColor,
                                    height: 1.4,
                                  ),
                                ),
                                const SizedBox(height: 20),
                                if (widget.isCaregiver)
                                  GestureDetector(
                                    onTap: () => _showAddContactDialog(),
                                    child: Container(
                                      width: double.infinity,
                                      height: 50,
                                      decoration: BoxDecoration(
                                        gradient: const LinearGradient(
                                          colors: [
                                            Color(0xFF00A36C),
                                            Color(0xFF00C882)
                                          ],
                                        ),
                                        borderRadius: BorderRadius.circular(25),
                                        boxShadow: [
                                          BoxShadow(
                                            color:
                                                emerald.withValues(alpha: 0.35),
                                            blurRadius: 12,
                                            offset: const Offset(0, 4),
                                          ),
                                        ],
                                      ),
                                      child: const Row(
                                        mainAxisAlignment:
                                            MainAxisAlignment.center,
                                        children: [
                                          Icon(Icons.add_rounded,
                                              color: Colors.white, size: 22),
                                          SizedBox(width: 8),
                                          Text(
                                            'Add Emergency Contact',
                                            style: TextStyle(
                                              fontSize: 15,
                                              fontWeight: FontWeight.bold,
                                              color: Colors.white,
                                            ),
                                          ),
                                        ],
                                      ),
                                    ),
                                  )
                                else
                                  Text(
                                    'Emergency contacts are managed by your caregiver.',
                                    style: TextStyle(
                                      fontSize: 13,
                                      color: secondaryTextColor,
                                      fontStyle: FontStyle.italic,
                                    ),
                                  ),
                              ],
                            ),
                          );
                        }

                        return Column(
                          children: [
                            if (primaryCaregiver != null &&
                                primaryContact != null)
                              _buildPinnedCaregiverCard({
                                ...primaryCaregiver,
                                'contactId': primaryContact.id,
                                'caregiverName':
                                    primaryContact.data()['name'] ??
                                        primaryCaregiver['caregiverName'],
                                'caregiverPhone':
                                    primaryContact.data()['phone'] ?? '',
                                'relationship':
                                    primaryContact.data()['relationship'] ??
                                        primaryCaregiver['relationship'],
                              }, theme, isDark, cardBgColor, primaryTextColor,
                                  secondaryTextColor, emerald),
                            if (primaryCaregiver != null &&
                                primaryContact == null)
                              const Padding(
                                  padding: EdgeInsets.only(bottom: 12),
                                  child: Text('SOS contact not configured')),
                            ...docs
                                .where((doc) => doc.id != primaryContact?.id)
                                .map((doc) {
                              final data = doc.data();
                              final id = doc.id;
                              final name = data['name'] as String? ?? 'Contact';
                              final rawPhone =
                                  (data['phone'] ?? '').toString().trim();
                              final phone =
                                  rawPhone.contains('@') ? '' : rawPhone;
                              final relationship =
                                  data['relationship'] as String? ??
                                      'Caregiver';

                              return Container(
                                margin: const EdgeInsets.only(bottom: 14),
                                padding: const EdgeInsets.all(16),
                                decoration: BoxDecoration(
                                  color: cardBgColor,
                                  borderRadius: BorderRadius.circular(24),
                                  boxShadow: [
                                    BoxShadow(
                                      color: Colors.black.withValues(
                                          alpha: isDark ? 0.2 : 0.03),
                                      blurRadius: 12,
                                      offset: const Offset(0, 4),
                                    ),
                                  ],
                                ),
                                child: Row(
                                  children: [
                                    AppAvatar(
                                      name: name,
                                      radius: 24,
                                    ),
                                    const SizedBox(width: 14),
                                    Expanded(
                                      child: Column(
                                        crossAxisAlignment:
                                            CrossAxisAlignment.start,
                                        children: [
                                          Row(
                                            children: [
                                              Expanded(
                                                child: Text(
                                                  name,
                                                  style: TextStyle(
                                                    fontSize: 16,
                                                    fontWeight: FontWeight.bold,
                                                    color: primaryTextColor,
                                                  ),
                                                  maxLines: 1,
                                                  overflow:
                                                      TextOverflow.ellipsis,
                                                ),
                                              ),
                                              Container(
                                                padding:
                                                    const EdgeInsets.symmetric(
                                                        horizontal: 8,
                                                        vertical: 2),
                                                decoration: BoxDecoration(
                                                  color: emerald.withValues(
                                                      alpha: 0.12),
                                                  borderRadius:
                                                      BorderRadius.circular(10),
                                                ),
                                                child: Text(
                                                  relationship,
                                                  style: const TextStyle(
                                                    fontSize: 11,
                                                    fontWeight: FontWeight.bold,
                                                    color: emerald,
                                                  ),
                                                ),
                                              ),
                                            ],
                                          ),
                                          const SizedBox(height: 4),
                                          Row(
                                            children: [
                                              Icon(Icons.phone_outlined,
                                                  size: 14,
                                                  color: secondaryTextColor),
                                              const SizedBox(width: 4),
                                              Text(
                                                phone.isNotEmpty
                                                    ? phone
                                                    : 'No phone number available',
                                                style: TextStyle(
                                                  fontSize: 13,
                                                  color: secondaryTextColor,
                                                  fontWeight: FontWeight.w500,
                                                  fontStyle: phone.isEmpty
                                                      ? FontStyle.italic
                                                      : FontStyle.normal,
                                                ),
                                              ),
                                            ],
                                          ),
                                        ],
                                      ),
                                    ),
                                    const SizedBox(width: 10),
                                    // Only linked caregivers can receive test SMS.
                                    if (linkedCaregiverUid != null &&
                                        data['caregiverUid'] ==
                                            linkedCaregiverUid)
                                      IconButton(
                                        icon: const Icon(LucideIcons.send,
                                            size: 18, color: emerald),
                                        tooltip: 'Send Test SMS',
                                        onPressed: () =>
                                            _sendTestSms({...data, 'id': id}),
                                      ),
                                    if (widget.isCaregiver)
                                      PopupMenuButton<String>(
                                        icon: Icon(Icons.more_vert_rounded,
                                            color: secondaryTextColor,
                                            size: 20),
                                        onSelected: (val) {
                                          if (val == 'edit') {
                                            _showAddContactDialog(
                                                existingContact: {
                                                  ...data,
                                                  'id': id
                                                });
                                          } else if (val == 'delete') {
                                            _deleteContact(id);
                                          }
                                        },
                                        itemBuilder: (ctx) => [
                                          const PopupMenuItem(
                                            value: 'edit',
                                            child: Row(
                                              children: [
                                                Icon(Icons.edit_outlined,
                                                    size: 18),
                                                SizedBox(width: 10),
                                                Text('Edit Contact'),
                                              ],
                                            ),
                                          ),
                                          const PopupMenuItem(
                                            value: 'delete',
                                            child: Row(
                                              children: [
                                                Icon(
                                                    Icons
                                                        .delete_outline_rounded,
                                                    size: 18,
                                                    color: Colors.red),
                                                SizedBox(width: 10),
                                                Text('Remove Contact',
                                                    style: TextStyle(
                                                        color: Colors.red)),
                                              ],
                                            ),
                                          ),
                                        ],
                                      ),
                                  ],
                                ),
                              );
                            }),
                            if (docs.isNotEmpty && widget.isCaregiver) ...[
                              const SizedBox(height: 10),
                              GestureDetector(
                                onTap: () => _showAddContactDialog(),
                                child: Container(
                                  width: double.infinity,
                                  height: 54,
                                  decoration: BoxDecoration(
                                    gradient: const LinearGradient(
                                      colors: [
                                        Color(0xFF00A36C),
                                        Color(0xFF00C882)
                                      ],
                                    ),
                                    borderRadius: BorderRadius.circular(27),
                                    boxShadow: [
                                      BoxShadow(
                                        color: emerald.withValues(alpha: 0.35),
                                        blurRadius: 14,
                                        offset: const Offset(0, 5),
                                      ),
                                    ],
                                  ),
                                  child: const Row(
                                    mainAxisAlignment: MainAxisAlignment.center,
                                    children: [
                                      Icon(Icons.add_rounded,
                                          color: Colors.white, size: 22),
                                      SizedBox(width: 8),
                                      Flexible(
                                        child: Text(
                                          'Add Emergency Contact',
                                          textAlign: TextAlign.center,
                                          style: TextStyle(
                                            fontSize: 16,
                                            fontWeight: FontWeight.bold,
                                            color: Colors.white,
                                          ),
                                        ),
                                      ),
                                    ],
                                  ),
                                ),
                              ),
                            ],
                          ],
                        );
                      },
                    ),
                  ],
                );
              },
            ),
            const SizedBox(height: 16),
          ],
        ),
      ),
    );
  }
}

class _ContactFormControllers extends StatefulWidget {
  final String initialName;
  final String initialPhone;
  final Widget Function(
      BuildContext, TextEditingController, TextEditingController) builder;
  const _ContactFormControllers(
      {required this.initialName,
      required this.initialPhone,
      required this.builder});

  @override
  State<_ContactFormControllers> createState() =>
      _ContactFormControllersState();
}

class _ContactFormControllersState extends State<_ContactFormControllers> {
  late final TextEditingController name =
      TextEditingController(text: widget.initialName);
  late final TextEditingController phone =
      TextEditingController(text: widget.initialPhone);

  @override
  void dispose() {
    name.dispose();
    phone.dispose();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) => widget.builder(context, name, phone);
}
