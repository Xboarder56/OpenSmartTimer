import OSTDesign
import Testing
@testable import OSTAppUI

/// Phase 0 placeholder: both modules build and link. Phase 2 adds the
/// view-state tests and the render gallery.
@MainActor
@Test func rootViewBuilds() {
    _ = RootView().body
    #expect(DesignPlaceholder.title == "OpenSmartTimer")
}
