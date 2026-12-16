import OSTAppUI
import SwiftUI

/// The app target is composition only (design spec 6.2). From phase 1 it
/// wires the concrete transports and stores into OSTAppUI.
@main
struct OpenSmartTimerApp: App {
    var body: some Scene {
        WindowGroup {
            RootView()
        }
    }
}
