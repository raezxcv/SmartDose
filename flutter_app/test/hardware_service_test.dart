import 'dart:async';
import 'dart:convert';

import 'package:cloud_firestore/cloud_firestore.dart';
import 'package:flutter_test/flutter_test.dart';
import 'package:http/http.dart' as http;
import 'package:http/testing.dart';
import 'package:smartdose/services/hardware_service.dart';

void main() {
  test('selected emergency compartments require compatible firmware', () {
    expect(HardwareService.supportsEmergencySlot('v3.4.7'), isTrue);
    expect(HardwareService.supportsEmergencySlot('v3.4.8'), isTrue);
    expect(HardwareService.supportsEmergencySlot('v3.4.6'), isFalse);
    expect(HardwareService.supportsEmergencySlot(null), isFalse);
    expect(HardwareService.supportsEmergencySlot('broken'), isFalse);
  });
  final start = DateTime.utc(2026, 10, 25, 8);
  Map<String, dynamic> onlineAt(DateTime time) => {
        'isOnline': true,
        'patientUid': 'patient-1',
        'lastHeartbeat': Timestamp.fromDate(time),
      };

  test('resume requires supported firmware and sends a non-dispense command',
      () async {
    var version = 'v3.4.28';
    var writes = 0;
    Map<String, dynamic>? sent;
    final service = HardwareService(
      getIdToken: (_) async => 'token',
      readDevice: (_) async => {...onlineAt(start), 'firmwareVersion': version},
      now: () => start,
      newId: () => 'resume-test',
      client: MockClient((request) async {
        if (request.method == 'PUT') {
          writes++;
          sent = jsonDecode(request.body) as Map<String, dynamic>;
          return http.Response('{}', 200);
        }
        if (request.url.path.endsWith('/resume-test.json')) {
          return http.Response(
              '{"id":"resume-test","status":"completed"}', 200);
        }
        return http.Response('null', 200);
      }),
    );
    await expectLater(
        service.sendCommand(
            deviceId: 'SD-0124',
            expectedPatientUid: 'patient-1',
            type: 'resume_schedules'),
        throwsA(isA<HardwareCommandException>()
            .having((e) => e.message, 'message', contains('firmware'))));
    expect(writes, 0);
    version = 'v3.4.29';
    await service.sendCommand(
        deviceId: 'SD-0124',
        expectedPatientUid: 'patient-1',
        type: 'resume_schedules');
    expect(writes, 1);
    expect(sent?['type'], 'resume_schedules');
    expect(sent?.containsKey('slot'), isFalse);
    expect(sent?.containsKey('quantity'), isFalse);
  });

  test('an older dispenser never receives a selected emergency command',
      () async {
    var requests = 0;
    final service = HardwareService(
      getIdToken: (_) async => 'test-id-token',
      readDevice: (_) async =>
          {...onlineAt(start), 'firmwareVersion': 'v3.4.6'},
      now: () => start,
      client: MockClient((_) async {
        requests++;
        return http.Response('null', 200);
      }),
    );
    await expectLater(
        service.sendCommand(
            deviceId: 'SD-0124',
            expectedPatientUid: 'patient-1',
            type: 'emergency',
            slot: 7,
            quantity: 1),
        throwsA(isA<HardwareCommandException>()
            .having((e) => e.message, 'message', contains('firmware'))));
    expect(requests, 0);
  });

  test('an emergency request preserves its selected slot in the command',
      () async {
    Map<String, dynamic>? sent;
    final service = HardwareService(
      getIdToken: (_) async => 'test-id-token',
      readDevice: (_) async =>
          {...onlineAt(start), 'firmwareVersion': 'v3.4.7'},
      now: () => start,
      newId: () => 'selection-7',
      client: MockClient((request) async {
        if (request.method == 'PUT') {
          sent = jsonDecode(request.body) as Map<String, dynamic>;
          return http.Response('{}', 200);
        }
        if (request.url.path.endsWith('emergency_selection-7.json')) {
          return http.Response(
              '{"id":"emergency_selection-7","status":"completed"}', 200);
        }
        return http.Response('null', 200);
      }),
    );
    await service.sendCommand(
        deviceId: 'SD-0124',
        expectedPatientUid: 'patient-1',
        type: 'emergency',
        slot: 7,
        quantity: 1);
    expect(sent?['slot'], 7);
    expect(sent?['quantity'], 1);
    expect(sent?['type'], 'dispense');
    expect(sent?['id'], 'emergency_selection-7');
  });

  test(
    'online requires a recent hardware heartbeat and explicit online flag',
    () {
      expect(HardwareService.isDeviceOnline(null, now: start), isFalse);
      expect(
        HardwareService.isDeviceOnline({'isOnline': true}, now: start),
        isFalse,
      );
      expect(
        HardwareService.isDeviceOnline(onlineAt(start), now: start),
        isTrue,
      );
      expect(
        HardwareService.isDeviceOnline(
          onlineAt(start.subtract(const Duration(seconds: 90))),
          now: start,
        ),
        isFalse,
      );
      expect(
        HardwareService.isDeviceOnline({
          ...onlineAt(start),
          'isOnline': false,
        }, now: start),
        isFalse,
      );
      expect(
        HardwareService.isDeviceOnline(
          onlineAt(start.add(const Duration(minutes: 1))),
          now: start,
        ),
        isFalse,
      );
    },
  );

  test('offline device never receives a hardware command', () async {
    var requests = 0;
    final service = HardwareService(
      getIdToken: (_) async => 'test-id-token',
      client: MockClient((_) async {
        requests++;
        return http.Response('null', 200);
      }),
      readDevice: (_) async =>
          onlineAt(start.subtract(const Duration(minutes: 2))),
      now: () => start,
    );
    await expectLater(
      service.sendCommand(
          expectedPatientUid: 'patient-1',
          deviceId: 'SD-0124',
          type: 'emergency'),
      throwsA(
        isA<HardwareCommandException>().having(
          (error) => error.message,
          'message',
          contains('offline'),
        ),
      ),
    );
    expect(requests, 0);
  });

  test('manual servo commands are unsupported and never sent', () async {
    var requests = 0;
    final service = HardwareService(
      getIdToken: (_) async => 'test-id-token',
      readDevice: (_) async => onlineAt(start),
      client: MockClient((_) async {
        requests++;
        return http.Response('null', 200);
      }),
    );
    await expectLater(
      service.sendCommand(
          expectedPatientUid: 'patient-1',
          deviceId: 'SD-0124',
          type: 'servo'),
      throwsA(isA<HardwareCommandException>().having(
        (error) => error.message,
        'message',
        contains('Unsupported dispenser command'),
      )),
    );
    expect(requests, 0);
  });

  test('invalid motor parameters never reach the dispenser', () async {
    var requests = 0;
    final service = HardwareService(
      getIdToken: (_) async => 'test-id-token',
      readDevice: (_) async => onlineAt(start),
      client: MockClient((_) async {
        requests++;
        return http.Response('null', 200);
      }),
    );
    await expectLater(
      service.sendCommand(
          expectedPatientUid: 'patient-1',
          deviceId: 'SD-0124',
          type: 'dispense',
          slot: 0,
          quantity: 1),
      throwsA(isA<HardwareCommandException>()),
    );
    expect(requests, 0);
  });

  test('a cached device link cannot send commands for its new patient',
      () async {
    var requests = 0;
    final service = HardwareService(
      getIdToken: (_) async => 'test-id-token',
      now: () => start,
      readDevice: (_) async => {
        ...onlineAt(start),
        'patientUid': 'new-patient',
      },
      client: MockClient((_) async {
        requests++;
        return http.Response('null', 200);
      }),
    );
    await expectLater(
      service.sendCommand(
          deviceId: 'SD-0124',
          expectedPatientUid: 'previous-patient',
          type: 'emergency'),
      throwsA(isA<HardwareCommandException>().having(
        (error) => error.message,
        'message',
        contains('account link changed'),
      )),
    );
    expect(requests, 0);
  });

  test(
    'sync sends once to paired device and waits for matching completion',
    () async {
      var now = start;
      var writes = 0;
      var polls = 0;
      final events = <String>[];
      final waits = <Duration>[];
      final service = HardwareService(
        getIdToken: (_) async => 'test-id-token',
        readDevice: (_) async => onlineAt(now),
        now: () => now,
        newId: () => 'command-1',
        delay: (duration) async {
          waits.add(duration);
          now = now.add(duration);
        },
        client: MockClient((request) async {
          expect(request.url.queryParameters['auth'], 'test-id-token');
          if (request.url.path.endsWith('/commands.json')) {
            return http.Response('null', 200);
          }
          expect(request.url.path, '/hardware/SD-0124/commands/command-1.json');
          if (request.method == 'PUT') {
            writes++;
            events.add('sent');
            expect(jsonDecode(request.body), {
              'id': 'command-1',
              'type': 'sync',
              'patientUid': 'patient-1',
              'requestedAt': {'.sv': 'timestamp'},
              'status': 'pending',
            });
            return http.Response(request.body, 200);
          }
          polls++;
          return http.Response(
            jsonEncode({
              'id': 'command-1',
              'status': polls == 1 ? 'processing' : 'completed',
            }),
            200,
          );
        }),
      );
      final result = await service.sendCommand(
        expectedPatientUid: 'patient-1',
        deviceId: 'sd-0124',
        type: 'sync',
        beforeSend: (id) async => events.add('request:$id'),
      );
      expect(result.id, 'command-1');
      expect(events, ['request:command-1', 'sent']);
      expect(writes, 1);
      expect(polls, 2);
      expect(waits, [const Duration(seconds: 2)]);
    },
  );

  test('hardware failure is reported instead of dispensing success', () async {
    var now = start;
    final service = HardwareService(
      getIdToken: (_) async => 'test-id-token',
      readDevice: (_) async => onlineAt(now),
      now: () => now,
      newId: () => 'failed-command',
      delay: (duration) async {
        now = now.add(duration);
      },
      client: MockClient((request) async {
        if (request.url.path.endsWith('/commands.json')) {
          return http.Response('null', 200);
        }
        if (request.method == 'PUT') return http.Response(request.body, 200);
        return http.Response(
          jsonEncode({
            'id': 'failed-command',
            'status': 'failed',
            'error': 'No pill drop detected',
          }),
          200,
        );
      }),
    );
    await expectLater(
      service.sendCommand(
          expectedPatientUid: 'patient-1',
          deviceId: 'SD-0124',
          type: 'emergency'),
      throwsA(
        isA<HardwareCommandException>()
            .having(
              (error) => error.message,
              'message',
              'No pill drop detected',
            )
            .having((error) => error.outcomeUnknown, 'outcomeUnknown', isFalse),
      ),
    );
  });

  test('unacknowledged command times out without resending', () async {
    var now = start;
    var writes = 0;
    final service = HardwareService(
      getIdToken: (_) async => 'test-id-token',
      readDevice: (_) async => onlineAt(now),
      now: () => now,
      newId: () => 'pending-command',
      acknowledgementWait: const Duration(seconds: 3),
      delay: (duration) async {
        now = now.add(duration);
      },
      client: MockClient((request) async {
        if (request.url.path.endsWith('/commands.json')) {
          return http.Response('null', 200);
        }
        if (request.method == 'PUT') {
          writes++;
          return http.Response(request.body, 200);
        }
        return http.Response(
          '{"id":"pending-command","status":"pending"}',
          200,
        );
      }),
    );
    await expectLater(
      service.sendCommand(
          expectedPatientUid: 'patient-1',
          deviceId: 'SD-0124',
          type: 'emergency'),
      throwsA(
        isA<HardwareCommandException>()
            .having((error) => error.outcomeUnknown, 'outcomeUnknown', isTrue)
            .having((error) => error.commandId, 'commandId', 'pending-command'),
      ),
    );
    expect(writes, 1);
  });

  test(
    'connection loss after delivery leaves outcome unknown and does not retry',
    () async {
      var writes = 0;
      final service = HardwareService(
        getIdToken: (_) async => 'test-id-token',
        readDevice: (_) async => onlineAt(start),
        now: () => start,
        newId: () => 'uncertain-command',
        client: MockClient((request) async {
          if (request.method == 'GET') return http.Response('null', 200);
          writes++;
          throw http.ClientException('Connection lost after upload');
        }),
      );
      await expectLater(
        service.sendCommand(
            expectedPatientUid: 'patient-1',
            deviceId: 'SD-0124',
            type: 'emergency'),
        throwsA(
          isA<HardwareCommandException>().having(
            (error) => error.outcomeUnknown,
            'outcomeUnknown',
            isTrue,
          ),
        ),
      );
      expect(writes, 1);
    },
  );

  test(
    'unfinished remote commands block new commands; expired pending does not',
    () async {
      var now = start;
      var writes = 0;
      var pendingAge = const Duration(seconds: 10);
      final service = HardwareService(
        getIdToken: (_) async => 'test-id-token',
        readDevice: (_) async => onlineAt(now),
        now: () => now,
        newId: () => 'new-command',
        delay: (duration) async {
          now = now.add(duration);
        },
        client: MockClient((request) async {
          if (request.url.path.endsWith('/commands.json')) {
            return http.Response(
              jsonEncode({
                'old-command': {
                  'status': 'pending',
                  'requestedAt':
                      now.subtract(pendingAge).millisecondsSinceEpoch,
                },
              }),
              200,
            );
          }
          if (request.method == 'PUT') {
            writes++;
            return http.Response(request.body, 200);
          }
          return http.Response(
            '{"id":"new-command","status":"completed"}',
            200,
          );
        }),
      );
      await expectLater(
        service.sendCommand(
            expectedPatientUid: 'patient-1', deviceId: 'SD-0124', type: 'sync'),
        throwsA(isA<HardwareCommandException>()),
      );
      expect(writes, 0);
      pendingAge = const Duration(seconds: 121);
      await service.sendCommand(
          expectedPatientUid: 'patient-1', deviceId: 'SD-0124', type: 'sync');
      expect(writes, 1);
    },
  );

  test(
    'simultaneous UI commands cannot overlap while waiting for acknowledgement',
    () async {
      final polling = Completer<void>();
      final release = Completer<void>();
      var now = start;
      var writes = 0;
      final service = HardwareService(
        getIdToken: (_) async => 'test-id-token',
        readDevice: (_) async => onlineAt(now),
        now: () => now,
        newId: () => 'first-command',
        delay: (duration) async => now = now.add(duration),
        client: MockClient((request) async {
          if (request.url.path.endsWith('/commands.json')) {
            return http.Response('null', 200);
          }
          if (request.method == 'PUT') {
            writes++;
            return http.Response(request.body, 200);
          }
          polling.complete();
          await release.future;
          return http.Response(
            '{"id":"first-command","status":"completed"}',
            200,
          );
        }),
      );
      final first = service.sendCommand(
          expectedPatientUid: 'patient-1', deviceId: 'SD-0124', type: 'sync');
      await polling.future;
      await expectLater(
        service.sendCommand(
            expectedPatientUid: 'patient-1',
            deviceId: 'SD-0124',
            type: 'restart'),
        throwsA(isA<HardwareCommandException>()),
      );
      release.complete();
      await first;
      expect(writes, 1);
    },
  );

  test(
      'an already completed command returns without the artificial polling wait',
      () async {
    var writes = 0;
    var acknowledgements = 0;
    final service = HardwareService(
      getIdToken: (_) async => 'test-id-token',
      readDevice: (_) async => onlineAt(start),
      now: () => start,
      newId: () => 'fast-command',
      delay: (_) async =>
          fail('A completed first acknowledgement must not wait.'),
      client: MockClient((request) async {
        if (request.url.path.endsWith('/commands.json')) {
          return http.Response('null', 200);
        }
        if (request.method == 'PUT') {
          writes++;
          return http.Response(request.body, 200);
        }
        acknowledgements++;
        return http.Response('{"id":"fast-command","status":"completed"}', 200);
      }),
    );
    final result = await service.sendCommand(
        deviceId: 'SD-0124', expectedPatientUid: 'patient-1', type: 'sync');
    expect(result.id, 'fast-command');
    expect(writes, 1);
    expect(acknowledgements, 1);
  });

  test('large terminal history is excluded while old processing still blocks',
      () async {
    final history = <String, Map<String, dynamic>>{
      for (var i = 0; i < 2000; i++)
        'past-$i': {
          'id': 'past-$i',
          'status': i.isEven ? 'completed' : 'failed'
        },
      'old-processing': {
        'id': 'old-processing',
        'status': 'processing',
        'requestedAt':
            start.subtract(const Duration(days: 1)).millisecondsSinceEpoch,
      },
    };
    var writes = 0;
    var returnedEntries = 0;
    final service = HardwareService(
      getIdToken: (_) async => 'test-id-token',
      readDevice: (_) async => onlineAt(start),
      now: () => start,
      client: MockClient((request) async {
        if (request.method == 'PUT') {
          writes++;
          return http.Response(request.body, 200);
        }
        expect(request.url.path, '/hardware/SD-0124/commands.json');
        expect(jsonDecode(request.url.queryParameters['orderBy']!), 'status');
        final first =
            jsonDecode(request.url.queryParameters['startAt']!) as String;
        final last =
            jsonDecode(request.url.queryParameters['endAt']!) as String;
        final filtered = Map.fromEntries(history.entries.where((entry) {
          final status = entry.value['status'] as String;
          return status.compareTo(first) >= 0 && status.compareTo(last) <= 0;
        }));
        returnedEntries = filtered.length;
        return http.Response(jsonEncode(filtered), 200);
      }),
    );
    await expectLater(
      service.sendCommand(
          deviceId: 'SD-0124', expectedPatientUid: 'patient-1', type: 'sync'),
      throwsA(isA<HardwareCommandException>().having(
          (error) => error.message, 'message', contains('unfinished command'))),
    );
    expect(returnedEntries, 1);
    expect(writes, 0);
  });

  test('a stalled device read expires before dispatch and cannot send later',
      () async {
    final read = Completer<Map<String, dynamic>?>();
    var requests = 0;
    final service = HardwareService(
      readDevice: (_) => read.future,
      getIdToken: (_) async => 'test-id-token',
      requestTimeout: const Duration(milliseconds: 10),
      client: MockClient((_) async {
        requests++;
        return http.Response('null', 200);
      }),
    );
    await expectLater(
      service.sendCommand(
          deviceId: 'SD-0124', expectedPatientUid: 'patient-1', type: 'sync'),
      throwsA(isA<HardwareCommandException>()
          .having((error) => error.outcomeUnknown, 'outcomeUnknown', false)),
    );
    read.complete(onlineAt(start));
    await Future<void>.delayed(Duration.zero);
    expect(requests, 0);
  });

  test(
      'a stalled pre-dispatch callback cannot send a command after its timeout',
      () async {
    final audit = Completer<void>();
    var writes = 0;
    String? auditedCommand;
    final service = HardwareService(
      readDevice: (_) async => onlineAt(start),
      now: () => start,
      getIdToken: (_) async => 'test-id-token',
      newId: () => 'audit-command',
      requestTimeout: const Duration(milliseconds: 10),
      client: MockClient((request) async {
        if (request.method == 'PUT') writes++;
        return http.Response('null', 200);
      }),
    );
    await expectLater(
      service.sendCommand(
        deviceId: 'SD-0124',
        expectedPatientUid: 'patient-1',
        type: 'emergency',
        beforeSend: (id) {
          auditedCommand = id;
          return audit.future;
        },
      ),
      throwsA(isA<HardwareCommandException>()
          .having((error) => error.outcomeUnknown, 'outcomeUnknown', false)),
    );
    expect(auditedCommand, 'audit-command');
    audit.complete();
    await Future<void>.delayed(Duration.zero);
    expect(writes, 0);
  });

  test('a stalled token expires before dispatch without an anonymous request',
      () async {
    final token = Completer<String?>();
    var requests = 0;
    final service = HardwareService(
      readDevice: (_) async => onlineAt(start),
      now: () => start,
      getIdToken: (_) => token.future,
      requestTimeout: const Duration(milliseconds: 10),
      client: MockClient((_) async {
        requests++;
        return http.Response('null', 200);
      }),
    );
    await expectLater(
      service.sendCommand(
          deviceId: 'SD-0124', expectedPatientUid: 'patient-1', type: 'sync'),
      throwsA(isA<HardwareCommandException>()
          .having((error) => error.outcomeUnknown, 'outcomeUnknown', false)
          .having(
              (error) => error.message, 'message', contains('authenticate'))),
    );
    token.complete('late-token');
    await Future<void>.delayed(Duration.zero);
    expect(requests, 0);
  });

  test('a stalled acknowledgement token reports unknown and never resends',
      () async {
    final token = Completer<String?>();
    var tokens = 0;
    var writes = 0;
    final service = HardwareService(
      readDevice: (_) async => onlineAt(start),
      now: () => start,
      newId: () => 'dispatched-command',
      getIdToken: (_) =>
          ++tokens <= 2 ? Future.value('test-id-token') : token.future,
      requestTimeout: const Duration(milliseconds: 10),
      client: MockClient((request) async {
        if (request.method == 'PUT') {
          writes++;
          return http.Response(request.body, 200);
        }
        return http.Response('null', 200);
      }),
    );
    await expectLater(
      service.sendCommand(
          deviceId: 'SD-0124', expectedPatientUid: 'patient-1', type: 'sync'),
      throwsA(isA<HardwareCommandException>()
          .having((error) => error.outcomeUnknown, 'outcomeUnknown', true)
          .having(
              (error) => error.commandId, 'commandId', 'dispatched-command')),
    );
    token.complete('late-token');
    await Future<void>.delayed(Duration.zero);
    expect(writes, 1);
  });

  test('stalled refresh after explicit write rejection remains definitive',
      () async {
    final token = Completer<String?>();
    var writes = 0;
    final service = HardwareService(
      readDevice: (_) async => onlineAt(start),
      now: () => start,
      getIdToken: (refresh) =>
          refresh ? token.future : Future.value('expired-token'),
      requestTimeout: const Duration(milliseconds: 10),
      client: MockClient((request) async {
        if (request.method == 'PUT') {
          writes++;
          return http.Response('{"error":"Unauthorized"}', 401);
        }
        return http.Response('null', 200);
      }),
    );
    await expectLater(
      service.sendCommand(
          deviceId: 'SD-0124', expectedPatientUid: 'patient-1', type: 'sync'),
      throwsA(isA<HardwareCommandException>()
          .having((error) => error.outcomeUnknown, 'outcomeUnknown', false)),
    );
    token.complete('late-refreshed-token');
    await Future<void>.delayed(Duration.zero);
    expect(writes, 1);
  });

  group('Authenticated hardware delivery', () {
    test('unapproved Firestore access explains approval and never reaches RTDB',
        () async {
      var requests = 0;
      final service = HardwareService(
        getIdToken: (_) async => 'test-id-token',
        readDevice: (_) async => throw FirebaseException(
            plugin: 'cloud_firestore', code: 'permission-denied'),
        client: MockClient((_) async {
          requests++;
          return http.Response('null', 200);
        }),
      );
      await expectLater(
        service.sendCommand(
            deviceId: 'SD-0124',
            expectedPatientUid: 'patient-1',
            type: 'emergency'),
        throwsA(isA<HardwareCommandException>()
            .having(
                (e) => e.message, 'message', contains('patient has approved'))
            .having((e) => e.outcomeUnknown, 'outcomeUnknown', isFalse)),
      );
      expect(requests, 0);
    });

    test('a signed-out caller never sends an anonymous RTDB request', () async {
      var requests = 0;
      final service = HardwareService(
        readDevice: (_) async => onlineAt(start),
        now: () => start,
        getIdToken: (_) async => null,
        client: MockClient((_) async {
          requests++;
          return http.Response('null', 200);
        }),
      );
      await expectLater(
        service.sendCommand(
            deviceId: 'SD-0124',
            expectedPatientUid: 'patient-1',
            type: 'emergency'),
        throwsA(isA<HardwareCommandException>()
            .having((e) => e.message, 'message', contains('Sign in'))
            .having((e) => e.outcomeUnknown, 'outcomeUnknown', isFalse)),
      );
      expect(requests, 0);
    });

    for (final rejectedMethod in ['GET', 'PUT']) {
      test('an explicit $rejectedMethod 401 refreshes once before retry',
          () async {
        var now = start;
        var token = 'expired-test-token';
        final refreshes = <bool>[];
        final writes = <String>[];
        var rejected = false;
        final service = HardwareService(
          readDevice: (_) async => onlineAt(now),
          now: () => now,
          newId: () => 'authorized-command',
          delay: (duration) async {
            now = now.add(duration);
          },
          getIdToken: (forceRefresh) async {
            refreshes.add(forceRefresh);
            if (forceRefresh) token = 'refreshed-test-token';
            return token;
          },
          client: MockClient((request) async {
            expect(request.url.queryParameters['auth'], token);
            if (request.method == 'PUT') writes.add(request.body);
            if (!rejected && request.method == rejectedMethod) {
              rejected = true;
              return http.Response('{"error":"Unauthorized"}', 401);
            }
            if (request.url.path.endsWith('/commands.json')) {
              return http.Response('null', 200);
            }
            if (request.method == 'PUT') {
              return http.Response(request.body, 200);
            }
            return http.Response(
                '{"id":"authorized-command","status":"completed"}', 200);
          }),
        );
        await service.sendCommand(
            deviceId: 'SD-0124', expectedPatientUid: 'patient-1', type: 'sync');
        expect(refreshes.where((force) => force).length, 1);
        expect(writes.length, rejectedMethod == 'PUT' ? 2 : 1);
        if (writes.length == 2) expect(writes.first, writes.last);
      });
    }

    test(
        'refresh failure after a rejected write is definitive and does not leak token errors',
        () async {
      var writes = 0;
      final service = HardwareService(
        readDevice: (_) async => onlineAt(start),
        now: () => start,
        getIdToken: (forceRefresh) async {
          if (forceRefresh) throw StateError('private-provider-detail');
          return 'expired-test-token';
        },
        client: MockClient((request) async {
          if (request.method == 'GET') return http.Response('null', 200);
          writes++;
          return http.Response('{"error":"Unauthorized"}', 401);
        }),
      );
      await expectLater(
        service.sendCommand(
            deviceId: 'SD-0124',
            expectedPatientUid: 'patient-1',
            type: 'emergency'),
        throwsA(isA<HardwareCommandException>()
            .having((e) => e.outcomeUnknown, 'outcomeUnknown', isFalse)
            .having((e) => e.message, 'message',
                isNot(contains('private-provider-detail')))),
      );
      expect(writes, 1);
    });

    test('permission rejection does not resend a command or claim completion',
        () async {
      var writes = 0;
      var refreshes = 0;
      final service = HardwareService(
        readDevice: (_) async => onlineAt(start),
        now: () => start,
        getIdToken: (forceRefresh) async {
          if (forceRefresh) refreshes++;
          return 'test-id-token';
        },
        client: MockClient((request) async {
          if (request.method == 'GET') return http.Response('null', 200);
          writes++;
          return http.Response('{"error":"Permission denied"}', 403);
        }),
      );
      await expectLater(
        service.sendCommand(
            deviceId: 'SD-0124',
            expectedPatientUid: 'patient-1',
            type: 'emergency'),
        throwsA(isA<HardwareCommandException>()
            .having((e) => e.message, 'message', contains('access was denied'))
            .having((e) => e.outcomeUnknown, 'outcomeUnknown', isFalse)),
      );
      expect(writes, 1);
      expect(refreshes, 0);
    });
  });
}
