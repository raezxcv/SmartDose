import 'dart:async';

/// Only the initial result has a deadline; an idle live subscription is healthy.
Stream<T> withPairingLoadDeadline<T>(Stream<T> source, Duration timeout) =>
    Stream<T>.multi((sink) {
      var received = false;
      final timer = Timer(timeout, () {
        if (!received) sink.addError(TimeoutException('Could not load data.'));
      });
      final subscription = source.listen((value) {
        received = true;
        timer.cancel();
        sink.add(value);
      }, onError: (Object error, StackTrace stack) {
        received = true;
        timer.cancel();
        sink.addError(error, stack);
      }, onDone: () {
        timer.cancel();
        if (!received) {
          sink.addError(StateError('The connection closed before loading.'));
        }
        sink.close();
      });
      sink.onCancel = () {
        timer.cancel();
        unawaited(subscription.cancel());
      };
    });
