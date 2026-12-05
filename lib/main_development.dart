import 'package:wade/app/app.dart';
import 'package:wade/bootstrap.dart';

Future<void> main() async {
  await bootstrap(() => const App());
}
