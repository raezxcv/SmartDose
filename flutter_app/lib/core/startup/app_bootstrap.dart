import 'dart:async';

import 'package:flutter/material.dart';

/// Paint a local startup screen before opening any platform service channels.
class AppBootstrap extends StatefulWidget {
  final Future<void> Function() initialize;
  final WidgetBuilder readyBuilder;
  final Duration startupTimeout;

  const AppBootstrap({
    super.key,
    required this.initialize,
    required this.readyBuilder,
    this.startupTimeout = const Duration(seconds: 15),
  });

  @override
  State<AppBootstrap> createState() => _AppBootstrapState();
}

class _AppBootstrapState extends State<AppBootstrap> {
  Future<void>? _pending;
  Timer? _deadline;
  bool _ready = false;
  bool _timedOut = false;
  bool _failed = false;

  @override
  void initState() {
    super.initState();
    WidgetsBinding.instance.addPostFrameCallback((_) {
      if (mounted) _start();
    });
  }

  void _start() {
    setState(() {
      _failed = false;
      _timedOut = false;
    });
    _deadline?.cancel();
    _deadline = Timer(widget.startupTimeout, () {
      if (mounted && !_ready) setState(() => _timedOut = true);
    });

    // A timeout does not cancel a platform call. Wait for the same call when
    // retrying a timeout instead of initializing the default Firebase app twice.
    if (_pending != null) return;
    final operation = Future<void>.sync(widget.initialize);
    _pending = operation;
    operation.then((_) {
      if (!mounted || !identical(_pending, operation)) return;
      _deadline?.cancel();
      setState(() {
        _pending = null;
        _ready = true;
        _timedOut = false;
      });
    }, onError: (Object error, StackTrace stack) {
      if (!mounted || !identical(_pending, operation)) return;
      _deadline?.cancel();
      debugPrint('SmartDose startup failed: $error');
      setState(() {
        _pending = null;
        _failed = true;
        _timedOut = false;
      });
    });
  }

  @override
  void dispose() {
    _deadline?.cancel();
    super.dispose();
  }

  @override
  Widget build(BuildContext context) {
    if (_ready) return widget.readyBuilder(context);
    final showRetry = _failed || _timedOut;
    return MaterialApp(
      title: 'SmartDose',
      debugShowCheckedModeBanner: false,
      theme: ThemeData(
        brightness: Brightness.light,
        fontFamily: 'PlusJakartaSans',
        colorScheme: ColorScheme.fromSeed(seedColor: const Color(0xFF00A36C)),
      ),
      home: Scaffold(
        backgroundColor: const Color(0xFF00A36C),
        body: SafeArea(
          child: Center(
            child: Padding(
              padding: const EdgeInsets.all(28),
              child: Column(
                mainAxisSize: MainAxisSize.min,
                children: [
                  Image.asset(
                    'assets/Smart Dose Logo No Bg.png',
                    width: 104,
                    height: 104,
                    errorBuilder: (_, __, ___) => const Icon(
                      Icons.medication_rounded,
                      color: Colors.white,
                      size: 80,
                    ),
                  ),
                  const SizedBox(height: 16),
                  const Text(
                    'SmartDose',
                    style: TextStyle(
                      color: Colors.white,
                      fontSize: 30,
                      fontWeight: FontWeight.bold,
                    ),
                  ),
                  const SizedBox(height: 20),
                  if (showRetry) ...[
                    Text(
                      _timedOut
                          ? 'Starting SmartDose is taking longer than expected.'
                          : 'We couldn’t start SmartDose.',
                      textAlign: TextAlign.center,
                      style: const TextStyle(color: Colors.white, fontSize: 16),
                    ),
                    const SizedBox(height: 16),
                    FilledButton(
                      onPressed: _start,
                      style: FilledButton.styleFrom(
                        backgroundColor: Colors.white,
                        foregroundColor: const Color(0xFF026845),
                      ),
                      child: const Text('Retry'),
                    ),
                  ] else ...[
                    const CircularProgressIndicator(color: Colors.white),
                    const SizedBox(height: 16),
                    const Text('Starting…',
                        style: TextStyle(color: Colors.white)),
                  ],
                ],
              ),
            ),
          ),
        ),
      ),
    );
  }
}
