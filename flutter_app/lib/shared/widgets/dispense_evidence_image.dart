import 'dart:typed_data';
import 'package:firebase_storage/firebase_storage.dart';
import 'package:flutter/material.dart';

/// Private Firebase Storage reads use the signed-in patient's/caregiver's auth.
/// A camera image documents the chute; it does not verify medication ingestion.
class DispenseEvidenceImage extends StatefulWidget {
  final String? path;
  final String? legacyUrl;
  final Future<Uint8List?> Function(String)? load;
  final BoxFit fit;
  const DispenseEvidenceImage(
      {super.key,
      this.path,
      this.legacyUrl,
      this.load,
      this.fit = BoxFit.cover});

  static bool hasPhoto(Map<String, dynamic> item) => [
        item['capturedPhotoPath'],
        item['capturedPhotoUrl'],
        item['imageUrl']
      ].any((value) => value is String && value.trim().isNotEmpty);

  @override
  State<DispenseEvidenceImage> createState() => _DispenseEvidenceImageState();
}

class _DispenseEvidenceImageState extends State<DispenseEvidenceImage> {
  Future<Uint8List?>? _image;
  @override
  void initState() {
    super.initState();
    _read();
  }

  @override
  void didUpdateWidget(DispenseEvidenceImage old) {
    super.didUpdateWidget(old);
    if (old.path != widget.path || old.load != widget.load) _read();
  }

  void _read() {
    final path = widget.path?.trim();
    _image = path == null || path.isEmpty ? null : _loadPrivate(path);
  }

  Future<Uint8List?> _loadPrivate(String path) async {
    try {
      if (!path.startsWith('dispense_captures/') ||
          path.split('/').length != 4 ||
          path.split('/').any((part) => part.isEmpty || part == '..')) {
        return null;
      }
      return await (widget.load?.call(path) ??
              FirebaseStorage.instance.ref(path).getData(4 * 1024 * 1024))
          .timeout(const Duration(seconds: 12));
    } catch (_) {
      // A retry can finish before the next build subscribes to FutureBuilder.
      // Resolve failure as data so disposal/scope changes never leak an error.
      return null;
    }
  }

  Widget _missing({bool error = false}) => Center(
      child: Padding(
          padding: const EdgeInsets.all(12),
          child: Column(mainAxisSize: MainAxisSize.min, children: [
            const Icon(Icons.camera_alt_outlined,
                color: Colors.white70, size: 30),
            const SizedBox(height: 8),
            Text(
                error
                    ? 'Photo unavailable. Check your connection and patient access.'
                    : 'No camera snapshot available',
                textAlign: TextAlign.center,
                style: const TextStyle(color: Colors.white70)),
            if (error)
              TextButton(
                  onPressed: () => setState(_read),
                  child: const Text('Retry photo')),
          ])));
  @override
  Widget build(BuildContext context) {
    if (_image != null) {
      return FutureBuilder<Uint8List?>(
          future: _image,
          builder: (context, result) {
            if (result.connectionState == ConnectionState.waiting) {
              return const Center(child: CircularProgressIndicator());
            }
            if (result.hasError || result.data == null) {
              return _missing(error: true);
            }
            return Image.memory(result.data!,
                fit: widget.fit,
                errorBuilder: (_, error, stack) => _missing(error: true));
          });
    }
    final uri = Uri.tryParse(widget.legacyUrl ?? '');
    if (uri != null && uri.scheme == 'https' && uri.host.isNotEmpty) {
      return Image.network(uri.toString(),
          fit: widget.fit,
          errorBuilder: (_, error, stack) => _missing(error: true));
    }
    return _missing();
  }
}
