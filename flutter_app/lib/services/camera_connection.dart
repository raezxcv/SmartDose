import 'package:cloud_firestore/cloud_firestore.dart';

/// A Pi camera has its own heartbeat. An ESP32 heartbeat cannot make video live.
class CameraConnection {
  final Uri? stream;
  final Uri? snapshot;
  final bool online;
  const CameraConnection({this.stream, this.snapshot, this.online = false});

  static Uri? _uri(dynamic value) {
    if (value is! String) return null;
    final uri = Uri.tryParse(value.trim());
    if (uri == null ||
        !const ['http', 'https'].contains(uri.scheme) ||
        uri.host.isEmpty ||
        uri.userInfo.isNotEmpty ||
        uri.hasFragment) {
      return null;
    }
    return uri;
  }

  static DateTime? _time(dynamic value) {
    if (value is Timestamp) return value.toDate();
    if (value is String) return DateTime.tryParse(value);
    if (value is int) return DateTime.fromMillisecondsSinceEpoch(value);
    return null;
  }

  factory CameraConnection.fromDevice(Map<String, dynamic>? data,
      {required String? patientUid,
      required String? deviceId,
      required DateTime now}) {
    if (data == null || patientUid == null || deviceId == null) {
      return const CameraConnection();
    }
    final owner = data['patientUid'];
    if (owner is String && owner != patientUid) {
      return const CameraConnection();
    }
    final modern = data.containsKey('cameraOnline') ||
        data.containsKey('cameraLastSeen') ||
        data.containsKey('cameraStreamUrl');
    if (modern &&
        (data['cameraPatientUid'] != patientUid ||
            data['cameraDeviceId'] != deviceId)) {
      return const CameraConnection();
    }
    final stream = _uri(data[modern ? 'cameraStreamUrl' : 'streamUrl']);
    final seen = _time(data[modern ? 'cameraLastSeen' : 'lastSeen']);
    final age = seen == null ? null : now.difference(seen);
    final fresh = age != null &&
        age >= const Duration(seconds: -30) &&
        age <
            (modern ? const Duration(seconds: 90) : const Duration(minutes: 5));
    final enabled = modern
        ? data['cameraOnline'] == true
        : data['isOnline'] == true ||
            const ['online', 'ready'].contains(data['status']);
    Uri? snapshot = modern ? _uri(data['cameraSnapshotUrl']) : null;
    if (snapshot != null &&
        stream != null &&
        snapshot.origin != stream.origin) {
      snapshot = null;
    }
    snapshot ??= stream?.replace(path: '/snapshot');
    return CameraConnection(
        stream: stream,
        snapshot: snapshot,
        online: enabled && fresh && stream != null);
  }
}
