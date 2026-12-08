// ignore_for_file: subtype_of_sealed_class
import 'dart:async';
import 'package:cloud_firestore/cloud_firestore.dart';

class MemoryFirestore implements FirebaseFirestore {
  final Map<String, Map<String, dynamic>> documents;
  final List<MemoryQuery> queries = [];
  final List<String> profileReads = [];
  final List<String> writes = [];
  final List<Map<String, dynamic>> writePayloads = [];
  final Map<String, Object> streamErrors = {};
  final Set<String> silentCollections = {};
  final Set<String> closedCollections = {};
  final Set<String> broadcastCollections = {};
  final Map<String, int> listenCounts = {};
  final List<StreamController<QuerySnapshot<Map<String, dynamic>>>> broadcasts =
      [];
  final List<StreamSubscription<void>> forwardingSubscriptions = [];
  Future<DocumentSnapshot<Map<String, dynamic>>>? pendingProfile;
  final changes = StreamController<void>.broadcast();
  bool ignoreQueryFilters = false;
  Object? writeError;
  MemoryFirestore(this.documents);

  void dispose() {
    for (final subscription in forwardingSubscriptions) {
      unawaited(subscription.cancel());
    }
    for (final controller in broadcasts) {
      unawaited(controller.close());
    }
    unawaited(changes.close());
  }

  @override
  dynamic noSuchMethod(Invocation invocation) {
    if (invocation.memberName == #batch) return MemoryBatch(this);
    if (invocation.memberName == #collection) {
      return MemoryCollection(
          this, invocation.positionalArguments.first as String);
    }
    return super.noSuchMethod(invocation);
  }
}

Map<String, dynamic> _applyChanges(
    Map<String, dynamic>? previous, Map<String, dynamic> changes) {
  final result = <String, dynamic>{...?previous};
  for (final entry in changes.entries) {
    final parts = entry.key.split('.');
    var target = result;
    for (final key in parts.take(parts.length - 1)) {
      final nested = Map<String, dynamic>.from(target[key] as Map? ?? {});
      target[key] = nested;
      target = nested;
    }
    target[parts.last] = entry.value == FieldValue.serverTimestamp()
        ? Timestamp.now()
        : entry.value;
  }
  return result;
}

class MemoryQuery implements Query<Map<String, dynamic>> {
  final MemoryFirestore database;
  final String path;
  final Map<String, dynamic> filters;
  MemoryQuery(this.database, this.path, [this.filters = const {}]);

  QuerySnapshot<Map<String, dynamic>> snapshot() => MemoryQuerySnapshot([
        for (final entry in database.documents.entries)
          if (entry.key.startsWith('$path/') &&
              !entry.key.substring(path.length + 1).contains('/') &&
              (database.ignoreQueryFilters ||
                  filters.entries.every(
                      (filter) => entry.value[filter.key] == filter.value)))
            MemoryQueryDocument(database, entry.key),
      ]);

  @override
  dynamic noSuchMethod(Invocation invocation) {
    if (invocation.memberName == #orderBy || invocation.memberName == #limit) {
      return this;
    }
    if (invocation.memberName == #where) {
      return MemoryQuery(database, path, {
        ...filters,
        invocation.positionalArguments.first as String:
            invocation.namedArguments[#isEqualTo],
      });
    }
    if (invocation.memberName == #snapshots) {
      database.queries.add(this);
      if (database.broadcastCollections.contains(path)) {
        final controller =
            StreamController<QuerySnapshot<Map<String, dynamic>>>.broadcast(
          onListen: () => database.listenCounts
              .update(path, (value) => value + 1, ifAbsent: () => 1),
        );
        database.broadcasts.add(controller);
        scheduleMicrotask(() => controller.add(snapshot()));
        database.forwardingSubscriptions.add(
            database.changes.stream.listen((_) => controller.add(snapshot())));
        return controller.stream;
      }
      return Stream<QuerySnapshot<Map<String, dynamic>>>.multi((sink) {
        database.listenCounts
            .update(path, (value) => value + 1, ifAbsent: () => 1);
        if (database.closedCollections.contains(path)) {
          sink.close();
          return;
        }
        final error = database.streamErrors[path];
        if (error != null) {
          sink.addError(error);
        } else if (!database.silentCollections.contains(path)) {
          sink.add(snapshot());
        }
        final subscription =
            database.changes.stream.listen((_) => sink.add(snapshot()));
        sink.onCancel = subscription.cancel;
      });
    }
    if (invocation.memberName == #get) {
      database.queries.add(this);
      return Future<QuerySnapshot<Map<String, dynamic>>>.value(snapshot());
    }
    return super.noSuchMethod(invocation);
  }
}

class MemoryCollection extends MemoryQuery
    implements CollectionReference<Map<String, dynamic>> {
  MemoryCollection(super.database, super.path);

  @override
  dynamic noSuchMethod(Invocation invocation) {
    if (invocation.memberName == #doc) {
      final id = invocation.positionalArguments.isEmpty ||
              invocation.positionalArguments.first == null
          ? 'generated-${database.writes.length}'
          : invocation.positionalArguments.first;
      return MemoryDocument(database, '$path/$id');
    }
    if (invocation.memberName == #add) {
      final reference =
          MemoryDocument(database, '$path/generated-${database.writes.length}');
      return reference
          .set(invocation.positionalArguments.first as Map<String, dynamic>)
          .then<DocumentReference<Map<String, dynamic>>>((_) => reference);
    }
    return super.noSuchMethod(invocation);
  }
}

class MemoryDocument implements DocumentReference<Map<String, dynamic>> {
  final MemoryFirestore database;
  final String documentPath;
  MemoryDocument(this.database, this.documentPath);

  @override
  dynamic noSuchMethod(Invocation invocation) {
    if (invocation.memberName == #path) return documentPath;
    if (invocation.memberName == #id) return documentPath.split('/').last;
    if (invocation.memberName == #collection) {
      return MemoryCollection(
          database, '$documentPath/${invocation.positionalArguments.first}');
    }
    if (invocation.memberName == #snapshots) {
      return Stream<DocumentSnapshot<Map<String, dynamic>>>.multi((sink) {
        final error = database.streamErrors[documentPath];
        if (database.closedCollections.contains(documentPath)) {
          sink.close();
        } else if (error != null) {
          sink.addError(error);
        } else if (!database.silentCollections.contains(documentPath)) {
          sink.add(MemoryDocumentSnapshot(database, documentPath));
        }
        final subscription = database.changes.stream.listen(
            (_) => sink.add(MemoryDocumentSnapshot(database, documentPath)));
        sink.onCancel = subscription.cancel;
      });
    }
    if (invocation.memberName == #get) {
      database.profileReads.add(documentPath);
      if (database.pendingProfile != null) return database.pendingProfile;
      return Future<DocumentSnapshot<Map<String, dynamic>>>.value(
          MemoryDocumentSnapshot(database, documentPath));
    }
    if (invocation.memberName == #delete) {
      if (database.writeError != null) {
        return Future<void>.error(database.writeError!);
      }
      database.writes.add(documentPath);
      database.documents.remove(documentPath);
      database.changes.add(null);
      return Future<void>.value();
    }
    if (invocation.memberName == #set || invocation.memberName == #update) {
      if (database.writeError != null) {
        return Future<void>.error(database.writeError!);
      }
      database.writes.add(documentPath);
      database.writePayloads.add(Map<String, dynamic>.from(
          invocation.positionalArguments.first as Map));
      database.documents[documentPath] = _applyChanges(
          database.documents[documentPath],
          Map<String, dynamic>.from(
              invocation.positionalArguments.first as Map));
      database.changes.add(null);
      return Future<void>.value();
    }
    return super.noSuchMethod(invocation);
  }
}

class MemoryDocumentSnapshot implements DocumentSnapshot<Map<String, dynamic>> {
  final MemoryFirestore database;
  final String path;
  MemoryDocumentSnapshot(this.database, this.path);

  @override
  dynamic noSuchMethod(Invocation invocation) {
    if (invocation.memberName == #exists) {
      return database.documents.containsKey(path);
    }
    if (invocation.memberName == #id) return path.split('/').last;
    if (invocation.memberName == #data) return database.documents[path];
    if (invocation.memberName == #reference) {
      return MemoryDocument(database, path);
    }
    return super.noSuchMethod(invocation);
  }
}

class MemoryBatch implements WriteBatch {
  final MemoryFirestore database;
  final List<void Function()> changes = [];
  MemoryBatch(this.database);

  @override
  dynamic noSuchMethod(Invocation invocation) {
    if (invocation.memberName == #delete) {
      final reference = invocation.positionalArguments[0] as MemoryDocument;
      changes.add(() {
        database.documents.remove(reference.documentPath);
        database.writes.add(reference.documentPath);
      });
      return this;
    }
    if (invocation.memberName == #update || invocation.memberName == #set) {
      final reference = invocation.positionalArguments[0] as MemoryDocument;
      final data =
          Map<String, dynamic>.from(invocation.positionalArguments[1] as Map);
      changes.add(() {
        database.documents[reference.documentPath] =
            _applyChanges(database.documents[reference.documentPath], data);
        database.writes.add(reference.documentPath);
      });
      return this;
    }
    if (invocation.memberName == #commit) {
      if (database.writeError != null) {
        return Future<void>.error(database.writeError!);
      }
      for (final change in changes) {
        change();
      }
      database.changes.add(null);
      return Future<void>.value();
    }
    return super.noSuchMethod(invocation);
  }
}

class MemoryQueryDocument extends MemoryDocumentSnapshot
    implements QueryDocumentSnapshot<Map<String, dynamic>> {
  MemoryQueryDocument(super.database, super.path);
}

class MemoryQuerySnapshot implements QuerySnapshot<Map<String, dynamic>> {
  final List<QueryDocumentSnapshot<Map<String, dynamic>>> documents;
  MemoryQuerySnapshot(this.documents);

  @override
  dynamic noSuchMethod(Invocation invocation) {
    if (invocation.memberName == #docs) return documents;
    return super.noSuchMethod(invocation);
  }
}
