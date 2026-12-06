import 'package:flutter_test/flutter_test.dart';
import 'package:wade/app/app.dart';

void main() {
  group('App', () {
    testWidgets('opens the fluid experiment', (tester) async {
      await tester.pumpWidget(const App());
      expect(find.text('Wade fluid experiment'), findsOneWidget);
    });
  });
}
