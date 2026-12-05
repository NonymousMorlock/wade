import 'package:flutter_test/flutter_test.dart';
import 'package:wade/app/app.dart';

void main() {
  group('App', () {
    testWidgets('opens the rendering baseline', (tester) async {
      await tester.pumpWidget(const App());
      expect(find.text('Wade rendering baseline'), findsOneWidget);
    });
  });
}
