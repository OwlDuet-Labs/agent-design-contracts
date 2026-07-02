// ADC-IMPLEMENTS: <fixture-dart-rpc-01>
//
// Minimal RPC-server entry point for the Dart ULL fixture. In a "list-symbols"
// invocation it prints the library's public symbols as a JSON array. This
// source is intentionally NOT built/`dart pub get`'d in the test setup — the
// ULL RPC-bridge tests skip-without-a-built-binary (see test_rpc_bridge.py) so
// a clean checkout stays green without a Dart SDK.

import 'dart:io';

void main(List<String> args) {
  if (args.isNotEmpty && args[0] == 'list-symbols') {
    stdout.writeln('["add", "multiply", "divide"]');
    return;
  }
  // Real RPC serving mode would go here.
}
