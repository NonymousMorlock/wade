import 'dart:convert';
import 'dart:io';
import 'dart:typed_data';

import 'package:wade/audio/pcm_shaker.dart';

void main(List<String> arguments) {
  if (arguments.length != 1) throw ArgumentError('Expected fixture directory');
  final root = Directory(arguments.single);
  final raw = File('${root.path}/fixture.f32le').readAsBytesSync();
  final shaker = PcmShaker();
  final rows = StringBuffer('time_s,acceleration_m_s2,level\n');
  final watch = Stopwatch()..start();
  for (var byte = 0; byte < raw.length;) {
    final end = (byte + 2048 * 8).clamp(0, raw.length);
    final block = shaker.process(
      Uint8List.sublistView(raw, byte, end),
      channels: 2,
      arrivalMicros: 1000000 + (end / 8 / 48000 * 1000000).round(),
    );
    for (var i = 0; i < block.acceleration.length; ++i) {
      rows.writeln(
        '${(block.startMicros - 1000000 + i * 3000) / 1000000},'
        '${block.acceleration[i]},${shaker.level}',
      );
    }
    byte = end;
  }
  watch.stop();
  if (shaker.resyncs != 0 || shaker.frames != raw.length ~/ 8) {
    throw StateError('PCM frame accounting failed');
  }
  File('${root.path}/drive.csv').writeAsStringSync(rows.toString());
  final summary = {
    'frames': shaker.frames,
    'resyncs': shaker.resyncs,
    'seconds': shaker.frames / 48000,
    'processing_wall_ms': watch.elapsedMicroseconds / 1000,
    'peak_acceleration_m_s2': shaker.peakAcceleration,
  };
  File('${root.path}/pcm-check.json')
      .writeAsStringSync('${jsonEncode(summary)}\n');
  stdout.writeln(jsonEncode(summary));
}
