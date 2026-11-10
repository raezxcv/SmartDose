import 'dart:async';

/// Limits the first result, while allowing healthy live streams to stay idle.
Stream<T> withInitialDataDeadline<T>(Stream<T> source,
    {Duration timeout = const Duration(seconds: 12)}) {
  return Stream<T>.multi((sink) {
    var received = false;
    final timer = Timer(timeout, () {
      if (!received) {
        sink.addError(TimeoutException('The initial data load timed out.'));
      }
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
        sink.addError(StateError('The data connection closed before loading.'));
      }
      sink.close();
    });
    sink.onCancel = () {
      timer.cancel();
      unawaited(subscription.cancel());
    };
  });
}
