// Screens, navigation, strings and haptics (design spec 6.10). Phase 2 onward.
// Screens see only OSTCore types; check_policy.py enforces the import table.
import OSTCore
import OSTDesign
import SwiftUI

/// The phase 0 placeholder screen.
public struct RootView: View {
    public init() {}

    public var body: some View {
        VStack(spacing: 12) {
            Text(DesignPlaceholder.title)
                .font(.title)
            Text("Placeholder")
                .foregroundStyle(.secondary)
        }
        .padding()
        .accessibilityIdentifier("root.placeholder")
    }
}
