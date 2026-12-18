import AppKit
import ApplicationServices
import CoreGraphics
import Darwin
import Foundation

struct RelativePoint: Equatable {
    let x: Double
    let y: Double
}

struct ClickSequence: Equatable {
    var discover: RelativePoint = RelativePoint(x: 29, y: 250)
    var miniPrograms: RelativePoint = RelativePoint(x: 155, y: 260)
    var pinnedTrendPro: RelativePoint = RelativePoint(x: 350, y: 355)
    var recentTrendPro: RelativePoint = RelativePoint(x: 350, y: 218)
}

struct WindowCandidate {
    let layer: Int
    let owner: String
    let name: String
    let pid: Int32
    let windowNumber: Int
    let isOnscreen: Bool
    let bounds: CGRect
    let alpha: Double

    init(
        layer: Int,
        owner: String,
        name: String,
        pid: Int32,
        windowNumber: Int,
        isOnscreen: Bool,
        bounds: CGRect,
        alpha: Double = 1.0
    ) {
        self.layer = layer
        self.owner = owner
        self.name = name
        self.pid = pid
        self.windowNumber = windowNumber
        self.isOnscreen = isOnscreen
        self.bounds = bounds
        self.alpha = alpha
    }
}

enum OpenerError: Error, CustomStringConvertible {
    case invalidArguments(String)
    case insecureConfig(String)
    case permissionDenied(String)
    case focusLost(String)
    case invalidWindow(String)
    case windowOccluded(String)
    case invalidCoordinates(String)
    case eventCreationFailed(String)

    var description: String {
        switch self {
        case .invalidArguments(let msg): return msg
        case .insecureConfig(let msg): return msg
        case .permissionDenied(let msg): return msg
        case .focusLost(let msg): return msg
        case .invalidWindow(let msg): return msg
        case .windowOccluded(let msg): return msg
        case .invalidCoordinates(let msg): return msg
        case .eventCreationFailed(let msg): return msg
        }
    }
}

let officialBundleID = "com.tencent.xinWeChat"
let officialAppBundle = "/Applications/WeChat.app"
let officialExecutable = "/Applications/WeChat.app/Contents/MacOS/WeChat"
let officialAppPrefix = "/Applications/WeChat.app/"
let minMainWidth: CGFloat = 700
let minMainHeight: CGFloat = 500
let wechatNames: Set<String> = ["WeChat", "微信"]
let trendProTitle = "趋势动物Pro"

func isMainWeChatWindow(_ win: WindowCandidate) -> Bool {
    guard win.layer == 0,
          win.isOnscreen,
          wechatNames.contains(win.owner),
          wechatNames.contains(win.name),
          win.bounds.width.isFinite,
          win.bounds.height.isFinite,
          win.bounds.width >= minMainWidth,
          win.bounds.height >= minMainHeight else {
        return false
    }
    return true
}

func isTrendProWindow(_ win: WindowCandidate) -> Bool {
    return win.layer == 0
        && win.isOnscreen
        && wechatNames.contains(win.owner)
        && win.name == trendProTitle
}

func isLoginWeChatWindow(_ win: WindowCandidate) -> Bool {
    return win.layer == 0
        && win.isOnscreen
        && wechatNames.contains(win.owner)
        && wechatNames.contains(win.name)
        && win.bounds.width.isFinite
        && win.bounds.height.isFinite
        && win.bounds.width >= 150
        && win.bounds.height >= 150
        && (win.bounds.width < minMainWidth || win.bounds.height < minMainHeight)
}

func shouldAbortForLoginWindow(_ windows: [WindowCandidate]) -> Bool {
    return findMainWindow(windows) == nil && windows.contains(where: isLoginWeChatWindow)
}

func resolveClickPoint(relative: RelativePoint, windowBounds: CGRect) throws -> CGPoint {
    guard windowBounds.origin.x.isFinite,
          windowBounds.origin.y.isFinite,
          windowBounds.width.isFinite,
          windowBounds.height.isFinite,
          windowBounds.width >= minMainWidth,
          windowBounds.height >= minMainHeight else {
        throw OpenerError.invalidWindow("WeChat main window bounds are invalid or below 700x500")
    }
    guard relative.x.isFinite,
          relative.y.isFinite,
          relative.x >= 0,
          relative.x < Double(windowBounds.width),
          relative.y >= 0,
          relative.y < Double(windowBounds.height) else {
        throw OpenerError.invalidCoordinates("relative click coordinate is outside main window bounds")
    }
    let absX = Double(windowBounds.origin.x) + relative.x
    let absY = Double(windowBounds.origin.y) + relative.y
    guard absX.isFinite, absY.isFinite else {
        throw OpenerError.invalidCoordinates("screen click coordinate is non-finite")
    }
    return CGPoint(x: absX, y: absY)
}

func topmostWindowAt(point: CGPoint, orderedWindows: [WindowCandidate]) -> WindowCandidate? {
    for win in orderedWindows {
        guard win.isOnscreen,
              win.layer >= 0,
              win.alpha > 0.0 else {
            continue
        }
        if win.bounds.contains(point) {
            return win
        }
    }
    return nil
}

func validateClickPreconditions(
    preflightAccess: Bool,
    frontmostBundleID: String?,
    mainWindow: WindowCandidate,
    relative: RelativePoint,
    orderedWindows: [WindowCandidate]
) throws -> CGPoint {
    guard preflightAccess else {
        throw OpenerError.permissionDenied("Accessibility permission unavailable (CGPreflightPostEventAccess)")
    }
    guard frontmostBundleID == officialBundleID else {
        throw OpenerError.focusLost("com.tencent.xinWeChat is not frontmost")
    }
    guard isMainWeChatWindow(mainWindow) else {
        throw OpenerError.invalidWindow("main WeChat window is not visible with minimum 700x500 size")
    }
    let screenPoint = try resolveClickPoint(relative: relative, windowBounds: mainWindow.bounds)
    guard topmostWindowAt(point: screenPoint, orderedWindows: orderedWindows)?.windowNumber == mainWindow.windowNumber else {
        throw OpenerError.windowOccluded("target click point is covered by another window")
    }
    return screenPoint
}

func parsePointString(_ raw: String) throws -> RelativePoint {
    let parts = raw.split(separator: ",", omittingEmptySubsequences: false)
    guard parts.count == 2,
          let x = Double(parts[0].trimmingCharacters(in: .whitespaces)),
          let y = Double(parts[1].trimmingCharacters(in: .whitespaces)),
          x.isFinite, y.isFinite else {
        throw OpenerError.invalidArguments("expected coordinate pair X,Y")
    }
    return RelativePoint(x: x, y: y)
}

func parseJSONPoint(_ value: Any) throws -> RelativePoint {
    if let arr = value as? [Any], arr.count == 2,
       let xNum = arr[0] as? NSNumber,
       let yNum = arr[1] as? NSNumber {
        let x = xNum.doubleValue
        let y = yNum.doubleValue
        guard x.isFinite, y.isFinite else {
            throw OpenerError.invalidCoordinates("non-finite JSON point")
        }
        return RelativePoint(x: x, y: y)
    }
    if let dict = value as? [String: Any],
       let xNum = dict["x"] as? NSNumber,
       let yNum = dict["y"] as? NSNumber {
        let x = xNum.doubleValue
        let y = yNum.doubleValue
        guard x.isFinite, y.isFinite else {
            throw OpenerError.invalidCoordinates("non-finite JSON point")
        }
        return RelativePoint(x: x, y: y)
    }
    throw OpenerError.insecureConfig("invalid coordinate entry in config JSON")
}

func readPrivateConfigJSON(at path: String) throws -> [String: Any] {
    guard path.hasPrefix("/") else {
        throw OpenerError.insecureConfig("config path must be absolute")
    }
    let components = (path as NSString).pathComponents
    guard components.count >= 2,
          components.first == "/",
          !components.contains(".."),
          !components.dropFirst().contains(".") else {
        throw OpenerError.insecureConfig("noncanonical config path")
    }
    let leaf = components.last!
    guard !leaf.isEmpty, leaf != "/" else {
        throw OpenerError.insecureConfig("invalid config filename")
    }

    var dirFD = open("/", O_RDONLY | O_DIRECTORY)
    guard dirFD >= 0 else {
        throw OpenerError.insecureConfig("unable to open root directory")
    }
    for component in components.dropFirst().dropLast() {
        let nextFD = openat(dirFD, component, O_RDONLY | O_DIRECTORY | O_NOFOLLOW)
        close(dirFD)
        guard nextFD >= 0 else {
            throw OpenerError.insecureConfig("symlink or invalid parent directory component")
        }
        dirFD = nextFD
    }
    let fd = openat(dirFD, leaf, O_RDONLY | O_NOFOLLOW | O_NONBLOCK)
    close(dirFD)
    guard fd >= 0 else {
        throw OpenerError.insecureConfig("unable to open config securely")
    }
    defer { close(fd) }
    var fst = stat()
    guard fstat(fd, &fst) == 0,
          (fst.st_mode & S_IFMT) == S_IFREG,
          fst.st_uid == getuid(),
          (fst.st_mode & 0o077) == 0,
          fst.st_size <= 65536 else {
        throw OpenerError.insecureConfig("config file descriptor validation failed")
    }
    let handle = FileHandle(fileDescriptor: fd, closeOnDealloc: false)
    let data = handle.readDataToEndOfFile()
    guard let obj = try JSONSerialization.jsonObject(with: data) as? [String: Any] else {
        throw OpenerError.insecureConfig("config JSON must be an object")
    }
    return obj
}

func applyConfigOverrides(_ obj: [String: Any], to sequence: inout ClickSequence) throws {
    let source = (obj["coordinates"] as? [String: Any]) ?? obj
    if let v = source["discover"] {
        sequence.discover = try parseJSONPoint(v)
    }
    if let v = source["mini_programs"] {
        sequence.miniPrograms = try parseJSONPoint(v)
    }
    if let v = source["pinned_trend_pro"] {
        sequence.pinnedTrendPro = try parseJSONPoint(v)
    }
    if let v = source["recent_trend_pro"] {
        sequence.recentTrendPro = try parseJSONPoint(v)
    }
}

func resolveClickSequence(
    configPath: String?,
    defaultConfigPath: String?,
    cliDiscover: RelativePoint?,
    cliMiniPrograms: RelativePoint?,
    cliPinned: RelativePoint?,
    cliRecent: RelativePoint?
) throws -> ClickSequence {
    var sequence = ClickSequence()
    if let cfg = configPath {
        let obj = try readPrivateConfigJSON(at: cfg)
        try applyConfigOverrides(obj, to: &sequence)
    } else if let defaultCfg = defaultConfigPath {
        var st = stat()
        if lstat(defaultCfg, &st) == 0 {
            let obj = try readPrivateConfigJSON(at: defaultCfg)
            try applyConfigOverrides(obj, to: &sequence)
        }
    }
    if let pt = cliDiscover { sequence.discover = pt }
    if let pt = cliMiniPrograms { sequence.miniPrograms = pt }
    if let pt = cliPinned { sequence.pinnedTrendPro = pt }
    if let pt = cliRecent { sequence.recentTrendPro = pt }
    return sequence
}

func executablePathForPID(_ pid: Int32) -> String? {
    let bufSize = Int(MAXPATHLEN) * 4
    var buffer = [CChar](repeating: 0, count: bufSize)
    let ret = proc_pidpath(pid, &buffer, UInt32(bufSize))
    guard ret > 0 else { return nil }
    return String(cString: buffer)
}

func parseWindowCandidate(_ entry: [String: Any]) -> WindowCandidate? {
    guard let layer = entry[kCGWindowLayer as String] as? Int,
          let wid = entry[kCGWindowNumber as String] as? Int,
          let boundsDict = entry[kCGWindowBounds as String] as? NSDictionary else {
        return nil
    }
    var rect = CGRect.zero
    guard CGRectMakeWithDictionaryRepresentation(boundsDict, &rect) else {
        return nil
    }
    let pidNum = (entry[kCGWindowOwnerPID as String] as? Int) ?? 0
    let owner = (entry[kCGWindowOwnerName as String] as? String) ?? ""
    let pid = Int32(pidNum)
    let name = (entry[kCGWindowName as String] as? String) ?? ""
    let onscreen = (entry[kCGWindowIsOnscreen as String] as? Bool) ?? false
    let alpha = (entry[kCGWindowAlpha as String] as? NSNumber)?.doubleValue ?? 1.0
    return WindowCandidate(
        layer: layer,
        owner: owner,
        name: name,
        pid: pid,
        windowNumber: wid,
        isOnscreen: onscreen,
        bounds: rect,
        alpha: alpha
    )
}

func allOnscreenWindows() -> [WindowCandidate] {
    let options: CGWindowListOption = [.optionOnScreenOnly, .excludeDesktopElements]
    guard let rawList = CGWindowListCopyWindowInfo(options, kCGNullWindowID) as? [[String: Any]] else {
        return []
    }
    return rawList.compactMap(parseWindowCandidate)
}

func liveWeChatWindows() -> [WindowCandidate] {
    let options: CGWindowListOption = [.optionAll, .excludeDesktopElements]
    guard let rawList = CGWindowListCopyWindowInfo(options, kCGNullWindowID) as? [[String: Any]] else {
        return []
    }
    var pidCache: [Int32: Bool] = [:]
    var out: [WindowCandidate] = []
    for entry in rawList {
        guard let candidate = parseWindowCandidate(entry),
              candidate.pid > 0,
              wechatNames.contains(candidate.owner) else {
            continue
        }
        let pid = candidate.pid
        let isOfficial: Bool
        if let cached = pidCache[pid] {
            isOfficial = cached
        } else if let exe = executablePathForPID(pid) {
            isOfficial = (exe == officialExecutable || exe.hasPrefix(officialAppPrefix))
            pidCache[pid] = isOfficial
        } else {
            isOfficial = false
            pidCache[pid] = false
        }
        guard isOfficial else { continue }
        out.append(candidate)
    }
    return out
}

func pumpRunLoop(for duration: TimeInterval) {
    let clamped = max(0.0, duration)
    guard clamped > 0.0 else {
        return
    }
    let target = ProcessInfo.processInfo.systemUptime + clamped
    _ = RunLoop.current.run(mode: .default, before: Date(timeIntervalSinceNow: clamped))
    let leftover = target - ProcessInfo.processInfo.systemUptime
    if leftover > 0.0 {
        usleep(useconds_t(max(1.0, leftover * 1_000_000.0)))
    }
}

func isOfficialWeChatFrontmost() -> Bool {
    _ = RunLoop.current.run(mode: .default, before: Date())
    guard let front = NSWorkspace.shared.frontmostApplication,
          front.bundleIdentifier == officialBundleID,
          let exe = front.executableURL?.path else {
        return false
    }
    return exe == officialExecutable
}

func openOfficialWeChatBundle(deadlineUptime: TimeInterval) {
    guard deadlineUptime - ProcessInfo.processInfo.systemUptime > 0.0 else {
        return
    }
    let proc = Process()
    proc.executableURL = URL(fileURLWithPath: "/usr/bin/open")
    proc.arguments = ["-a", officialAppBundle]
    proc.standardOutput = FileHandle.nullDevice
    proc.standardError = FileHandle.nullDevice
    do {
        try proc.run()
    } catch {
        return
    }
    while proc.isRunning {
        let remaining = deadlineUptime - ProcessInfo.processInfo.systemUptime
        if remaining <= 0.0 {
            break
        }
        let step = min(0.05, remaining)
        pumpRunLoop(for: step)
    }
    if proc.isRunning {
        proc.terminate()
    }
}

func activateOfficialWeChatWithHooks(
    isFrontmost: () -> Bool,
    activateCooperative: () -> Void,
    openFallback: (TimeInterval) -> Void,
    now: () -> TimeInterval,
    sleepStep: (TimeInterval) -> Void,
    timeoutSeconds: TimeInterval = 4.0,
    fallbackDelaySeconds: TimeInterval = 0.5,
    pollIntervalSeconds: TimeInterval = 0.1,
    maxFallbackTimeoutSeconds: TimeInterval = 2.0
) -> Bool {
    if isFrontmost() {
        return true
    }
    let start = now()
    let deadline = start + max(0.0, timeoutSeconds)
    let fallbackAt = start + max(0.0, fallbackDelaySeconds)
    activateCooperative()
    var fallbackRan = false
    while true {
        if isFrontmost() {
            return true
        }
        let current = now()
        if current >= deadline {
            return isFrontmost()
        }
        if !fallbackRan && current >= fallbackAt {
            fallbackRan = true
            let fallbackDeadline = min(deadline, current + max(0.0, maxFallbackTimeoutSeconds))
            if fallbackDeadline > current {
                openFallback(fallbackDeadline)
                if isFrontmost() {
                    return true
                }
            }
        }
        let step = min(pollIntervalSeconds, max(0.0, deadline - now()))
        if step <= 0 {
            return isFrontmost()
        }
        sleepStep(step)
    }
}

func activateOfficialWeChat(timeoutSeconds: Double = 4.0) -> Bool {
    let apps = NSRunningApplication.runningApplications(withBundleIdentifier: officialBundleID)
    guard let official = apps.first(where: { $0.executableURL?.path == officialExecutable }) else {
        return false
    }
    return activateOfficialWeChatWithHooks(
        isFrontmost: isOfficialWeChatFrontmost,
        activateCooperative: { _ = official.activate(options: []) },
        openFallback: { deadlineUptime in
            openOfficialWeChatBundle(deadlineUptime: deadlineUptime)
        },
        now: { ProcessInfo.processInfo.systemUptime },
        sleepStep: { step in pumpRunLoop(for: step) },
        timeoutSeconds: timeoutSeconds
    )
}

func ensureOfficialWeChatReady(
    initialWindows: [WindowCandidate],
    isRunning: () -> Bool,
    openBundle: (TimeInterval) -> Void,
    readWindows: () -> [WindowCandidate],
    now: () -> TimeInterval,
    sleepStep: (TimeInterval) -> Void
) -> [WindowCandidate] {
    if findTrendProWindow(initialWindows) != nil || shouldAbortForLoginWindow(initialWindows)
        || (isRunning() && findMainWindow(initialWindows) != nil) {
        return initialWindows
    }

    let start = now()
    let deadline = start + 4.0
    // Opening the running bundle also reopens a main window closed with ⌘W,
    // even when WeChat is already frontmost.
    openBundle(start + 2.0)
    while true {
        let windows = readWindows()
        if findTrendProWindow(windows) != nil || findMainWindow(windows) != nil
            || shouldAbortForLoginWindow(windows) {
            return windows
        }
        let remaining = deadline - now()
        if remaining <= 0 {
            return windows
        }
        sleepStep(min(0.1, remaining))
    }
}

func raiseMainWeChatWindow(pid: Int32, targetBounds: CGRect) {
    let app = AXUIElementCreateApplication(pid)
    var value: CFTypeRef?
    guard AXUIElementCopyAttributeValue(app, kAXWindowsAttribute as CFString, &value) == .success,
          let windows = value as? [AXUIElement] else {
        return
    }

    let matches = windows.filter { window in
        var position: CFTypeRef?
        var size: CFTypeRef?
        guard AXUIElementCopyAttributeValue(window, kAXPositionAttribute as CFString, &position) == .success,
              let position, CFGetTypeID(position) == AXValueGetTypeID(),
              AXUIElementCopyAttributeValue(window, kAXSizeAttribute as CFString, &size) == .success,
              let size, CFGetTypeID(size) == AXValueGetTypeID() else {
            return false
        }
        var point = CGPoint.zero
        var extent = CGSize.zero
        return AXValueGetValue(position as! AXValue, .cgPoint, &point)
            && AXValueGetValue(size as! AXValue, .cgSize, &extent)
            && CGRect(origin: point, size: extent) == targetBounds
    }
    guard matches.count == 1, let target = matches.first else { return }

    var minimized: CFTypeRef?
    if AXUIElementCopyAttributeValue(target, kAXMinimizedAttribute as CFString, &minimized) == .success,
       (minimized as? Bool) == true {
        AXUIElementSetAttributeValue(target, kAXMinimizedAttribute as CFString, kCFBooleanFalse)
    }
    AXUIElementPerformAction(target, kAXRaiseAction as CFString)
    pumpRunLoop(for: 0.15)
}

func postLeftClick(at screenPoint: CGPoint) throws {
    guard let move = CGEvent(
        mouseEventSource: nil,
        mouseType: .mouseMoved,
        mouseCursorPosition: screenPoint,
        mouseButton: .left
    ),
    let down = CGEvent(
        mouseEventSource: nil,
        mouseType: .leftMouseDown,
        mouseCursorPosition: screenPoint,
        mouseButton: .left
    ),
    let up = CGEvent(
        mouseEventSource: nil,
        mouseType: .leftMouseUp,
        mouseCursorPosition: screenPoint,
        mouseButton: .left
    ) else {
        throw OpenerError.eventCreationFailed("failed to construct CGEvent mouse click")
    }
    move.post(tap: .cghidEventTap)
    usleep(50_000)
    down.post(tap: .cghidEventTap)
    usleep(50_000)
    up.post(tap: .cghidEventTap)
}

func findMainWindow(_ windows: [WindowCandidate]) -> WindowCandidate? {
    return windows.first(where: isMainWeChatWindow)
}

func findTrendProWindow(_ windows: [WindowCandidate]) -> WindowCandidate? {
    return windows.first(where: isTrendProWindow)
}

func pollTrendProWindow(timeoutSeconds: Double) -> WindowCandidate? {
    let deadline = Date().addingTimeInterval(timeoutSeconds)
    while true {
        if let found = findTrendProWindow(liveWeChatWindows()) {
            return found
        }
        if Date() >= deadline {
            return nil
        }
        usleep(250_000)
    }
}

func expect(_ condition: Bool, _ message: String) throws {
    if !condition {
        throw OpenerError.invalidCoordinates("self-test failed: \(message)")
    }
}

func runSelfTest() throws {
    let validMain = WindowCandidate(
        layer: 0,
        owner: "WeChat",
        name: "微信",
        pid: 101,
        windowNumber: 42,
        isOnscreen: true,
        bounds: CGRect(x: 100, y: 80, width: 900, height: 650)
    )
    try expect(isMainWeChatWindow(validMain), "valid main window rejected")

    let smallLogin = WindowCandidate(
        layer: 0,
        owner: "WeChat",
        name: "微信",
        pid: 101,
        windowNumber: 41,
        isOnscreen: true,
        bounds: CGRect(x: 100, y: 80, width: 280, height: 380)
    )
    try expect(!isMainWeChatWindow(smallLogin), "280x380 login window accepted as main")

    let offscreenMain = WindowCandidate(
        layer: 0,
        owner: "WeChat",
        name: "微信",
        pid: 101,
        windowNumber: 43,
        isOnscreen: false,
        bounds: CGRect(x: 100, y: 80, width: 900, height: 650)
    )
    try expect(!isMainWeChatWindow(offscreenMain), "offscreen window accepted as main")

    let trend = WindowCandidate(
        layer: 0, owner: "WeChat", name: trendProTitle, pid: 101, windowNumber: 44,
        isOnscreen: true, bounds: CGRect(x: 100, y: 80, width: 414, height: 780)
    )
    let auxiliary = WindowCandidate(
        layer: 0, owner: "微信", name: "微信 (窗口)", pid: 101, windowNumber: 45,
        isOnscreen: true, bounds: CGRect(x: 100, y: 80, width: 576, height: 689)
    )
    let indicator = WindowCandidate(
        layer: 0, owner: "微信", name: "微信", pid: 101, windowNumber: 46,
        isOnscreen: true, bounds: CGRect(x: 100, y: 80, width: 149, height: 380)
    )
    let hiddenLogin = WindowCandidate(
        layer: 0, owner: "WeChat", name: "微信", pid: 101, windowNumber: 47,
        isOnscreen: false, bounds: smallLogin.bounds
    )
    try expect(isLoginWeChatWindow(smallLogin), "login window not detected")
    try expect(!isLoginWeChatWindow(validMain), "main window flagged as login")
    try expect(
        ![trend, auxiliary, indicator, hiddenLogin].contains(where: isLoginWeChatWindow),
        "a non-login window blocked reopening"
    )
    try expect(shouldAbortForLoginWindow([offscreenMain, smallLogin]), "visible login allowed reopening")
    try expect(!shouldAbortForLoginWindow([validMain, smallLogin]), "visible main did not take precedence")

    let readinessCases: [(initial: [WindowCandidate], running: Bool, appeared: [WindowCandidate],
                          expected: [Int], opens: Int, elapsed: TimeInterval)] = [
        ([smallLogin], true, [validMain], [41], 0, 0),
        ([trend], true, [validMain], [44], 0, 0),
        ([validMain], true, [], [42], 0, 0),
        ([], true, [validMain], [42], 1, 0.2),
        ([offscreenMain], true, [trend], [44], 1, 0.2),
        ([], false, [smallLogin], [41], 1, 0.2),
        ([], false, [validMain], [42], 1, 0.2),
        ([], false, [], [], 1, 4.0),
    ]
    for scenario in readinessCases {
        var elapsed = 0.0
        var openDeadlines: [TimeInterval] = []
        let windows = ensureOfficialWeChatReady(
            initialWindows: scenario.initial,
            isRunning: { scenario.running },
            openBundle: { openDeadlines.append($0) },
            readWindows: { elapsed >= 0.2 ? scenario.appeared : [] },
            now: { elapsed },
            sleepStep: { elapsed += $0 }
        )
        try expect(windows.map(\.windowNumber) == scenario.expected, "unexpected ready windows")
        try expect(openDeadlines == Array(repeating: 2.0, count: scenario.opens), "unexpected open request")
        try expect(abs(elapsed - scenario.elapsed) < 0.0001, "unbounded or premature readiness poll")
    }

    let seq = ClickSequence()
    let nonCoveringSibling = WindowCandidate(
        layer: 0,
        owner: "Finder",
        name: "Finder",
        pid: 202,
        windowNumber: 88,
        isOnscreen: true,
        bounds: CGRect(x: 1200, y: 900, width: 300, height: 200)
    )
    let transparentOverlay = WindowCandidate(
        layer: 0,
        owner: "WeChat",
        name: "",
        pid: 101,
        windowNumber: 89,
        isOnscreen: true,
        bounds: CGRect(x: 100, y: 80, width: 900, height: 650),
        alpha: 0.0
    )
    for pt in [seq.discover, seq.miniPrograms, seq.pinnedTrendPro, seq.recentTrendPro] {
        let screen = try validateClickPreconditions(
            preflightAccess: true,
            frontmostBundleID: officialBundleID,
            mainWindow: validMain,
            relative: pt,
            orderedWindows: [transparentOverlay, nonCoveringSibling, validMain]
        )
        try expect(screen.x == 100 + pt.x && screen.y == 80 + pt.y, "screen coordinate mismatch")
    }

    let modalCoveringPoint = WindowCandidate(
        layer: 0,
        owner: "WeChat",
        name: "微信",
        pid: 101,
        windowNumber: 90,
        isOnscreen: true,
        bounds: CGRect(x: 110, y: 310, width: 200, height: 200)
    )
    var occlusionRejected = false
    do {
        _ = try validateClickPreconditions(
            preflightAccess: true,
            frontmostBundleID: officialBundleID,
            mainWindow: validMain,
            relative: seq.discover,
            orderedWindows: [modalCoveringPoint, validMain]
        )
    } catch OpenerError.windowOccluded {
        occlusionRejected = true
    }
    try expect(occlusionRejected, "occluding WeChat modal window was not rejected")

    let unnamedRawDict: [String: Any] = [
        kCGWindowLayer as String: 0,
        kCGWindowNumber as String: 95,
        kCGWindowIsOnscreen as String: true,
        kCGWindowBounds as String: [
            "X": 110.0,
            "Y": 310.0,
            "Width": 200.0,
            "Height": 200.0,
        ],
    ]
    guard let unnamedCoveringOverlay = parseWindowCandidate(unnamedRawDict) else {
        throw OpenerError.invalidWindow("unnamed covering window was dropped by parseWindowCandidate")
    }
    try expect(unnamedCoveringOverlay.owner.isEmpty && unnamedCoveringOverlay.pid == 0, "unexpected unnamed metadata")
    var unnamedOcclusionRejected = false
    do {
        _ = try validateClickPreconditions(
            preflightAccess: true,
            frontmostBundleID: officialBundleID,
            mainWindow: validMain,
            relative: seq.discover,
            orderedWindows: [unnamedCoveringOverlay, validMain]
        )
    } catch OpenerError.windowOccluded {
        unnamedOcclusionRejected = true
    }
    try expect(unnamedOcclusionRejected, "unnamed covering window was not rejected")

    let badPoints = [
        RelativePoint(x: -1, y: 10),
        RelativePoint(x: 900, y: 10),
        RelativePoint(x: 10, y: 650),
        RelativePoint(x: .nan, y: 10),
        RelativePoint(x: 10, y: .infinity),
    ]
    for bad in badPoints {
        var rejected = false
        do {
            _ = try resolveClickPoint(relative: bad, windowBounds: validMain.bounds)
        } catch {
            rejected = true
        }
        try expect(rejected, "invalid coordinate was not rejected")
    }

    var permissionRejected = false
    do {
        _ = try validateClickPreconditions(
            preflightAccess: false,
            frontmostBundleID: officialBundleID,
            mainWindow: validMain,
            relative: seq.discover,
            orderedWindows: [validMain]
        )
    } catch OpenerError.permissionDenied {
        permissionRejected = true
    }
    try expect(permissionRejected, "missing accessibility permission was not rejected")

    var focusRejected = false
    do {
        _ = try validateClickPreconditions(
            preflightAccess: true,
            frontmostBundleID: "com.apple.Terminal",
            mainWindow: validMain,
            relative: seq.discover,
            orderedWindows: [validMain]
        )
    } catch OpenerError.focusLost {
        focusRejected = true
    }
    try expect(focusRejected, "non-WeChat frontmost app was not rejected")

    let rawTempPath = FileManager.default.temporaryDirectory.path
    guard let resolvedCStr = realpath(rawTempPath, nil) else {
        throw OpenerError.insecureConfig("unable to resolve temp directory")
    }
    let resolvedTempBase = URL(fileURLWithPath: String(cString: resolvedCStr))
    free(resolvedCStr)
    let tempDir = resolvedTempBase
        .appendingPathComponent("trend-opener-selftest-\(UUID().uuidString)")
    try FileManager.default.createDirectory(at: tempDir, withIntermediateDirectories: true)
    defer { try? FileManager.default.removeItem(at: tempDir) }

    var relativeRejected = false
    do {
        _ = try readPrivateConfigJSON(at: "coords.json")
    } catch OpenerError.insecureConfig {
        relativeRejected = true
    }
    try expect(relativeRejected, "relative config path was not rejected")

    let realSubdir = tempDir.appendingPathComponent("real-dir")
    try FileManager.default.createDirectory(at: realSubdir, withIntermediateDirectories: true)
    let cfgInSubdir = realSubdir.appendingPathComponent("coords.json").path
    let cfgData = try JSONSerialization.data(withJSONObject: [
        "discover": [33, 255],
        "mini_programs": ["x": 160, "y": 265],
    ])
    FileManager.default.createFile(
        atPath: cfgInSubdir,
        contents: cfgData,
        attributes: [.posixPermissions: 0o600]
    )
    let symParentDir = tempDir.appendingPathComponent("sym-dir").path
    try FileManager.default.createSymbolicLink(atPath: symParentDir, withDestinationPath: realSubdir.path)
    var symParentRejected = false
    do {
        _ = try readPrivateConfigJSON(at: "\(symParentDir)/coords.json")
    } catch OpenerError.insecureConfig {
        symParentRejected = true
    }
    try expect(symParentRejected, "symlinked parent directory in config path was not rejected")

    let cfgPath = cfgInSubdir
    var overridden = ClickSequence()
    let loaded = try readPrivateConfigJSON(at: cfgPath)
    try applyConfigOverrides(loaded, to: &overridden)
    try expect(overridden.discover == RelativePoint(x: 33, y: 255), "discover override mismatch")
    try expect(overridden.miniPrograms == RelativePoint(x: 160, y: 265), "mini_programs override mismatch")

    let cliPrecedence = try resolveClickSequence(
        configPath: cfgPath,
        defaultConfigPath: nil,
        cliDiscover: RelativePoint(x: 45, y: 275),
        cliMiniPrograms: nil,
        cliPinned: RelativePoint(x: 360, y: 370),
        cliRecent: nil
    )
    try expect(
        cliPrecedence.discover == RelativePoint(x: 45, y: 275),
        "CLI --discover must take precedence over config file"
    )
    try expect(
        cliPrecedence.miniPrograms == RelativePoint(x: 160, y: 265),
        "config mini_programs should apply when CLI flag is omitted"
    )
    try expect(
        cliPrecedence.pinnedTrendPro == RelativePoint(x: 360, y: 370),
        "CLI --pinned override should apply"
    )
    try expect(
        cliPrecedence.recentTrendPro == RelativePoint(x: 350, y: 218),
        "default recent_trend_pro should remain when omitted"
    )

    let badCfgPath = tempDir.appendingPathComponent("coords-0644.json").path
    FileManager.default.createFile(
        atPath: badCfgPath,
        contents: cfgData,
        attributes: [.posixPermissions: 0o644]
    )
    var modeRejected = false
    do {
        _ = try readPrivateConfigJSON(at: badCfgPath)
    } catch OpenerError.insecureConfig {
        modeRejected = true
    }
    try expect(modeRejected, "0644 config file was not rejected")

    let symCfgPath = tempDir.appendingPathComponent("coords-sym.json").path
    try FileManager.default.createSymbolicLink(atPath: symCfgPath, withDestinationPath: cfgPath)
    var symRejected = false
    do {
        _ = try readPrivateConfigJSON(at: symCfgPath)
    } catch OpenerError.insecureConfig {
        symRejected = true
    }
    try expect(symRejected, "symlink config file was not rejected")

    // Activation hook tests (0 UI events, monotonic uptime clock):
    // 1. Already frontmost -> no activate or open fallback called.
    var actCalls = 0
    var openCalls = 0
    var fakeTime: TimeInterval = 1000.0
    let alreadyFront = activateOfficialWeChatWithHooks(
        isFrontmost: { true },
        activateCooperative: { actCalls += 1 },
        openFallback: { _ in openCalls += 1 },
        now: { fakeTime },
        sleepStep: { fakeTime += $0 }
    )
    try expect(alreadyFront && actCalls == 0 && openCalls == 0, "already frontmost should not activate")

    // 2. Cooperative activate ignored on macOS 14+ -> LaunchServices open fallback brings WeChat front
    //    and receives an absolute monotonic deadline capped at current + 2.0s when ample budget remains.
    actCalls = 0
    openCalls = 0
    fakeTime = 1000.0
    var becameFront = false
    var capturedDeadline: TimeInterval = -1.0
    let recoveredFront = activateOfficialWeChatWithHooks(
        isFrontmost: { becameFront },
        activateCooperative: { actCalls += 1 },
        openFallback: { fallbackDeadline in
            openCalls += 1
            capturedDeadline = fallbackDeadline
            becameFront = true
        },
        now: { fakeTime },
        sleepStep: { fakeTime += $0 }
    )
    try expect(
        recoveredFront && actCalls == 1 && openCalls == 1 && abs(capturedDeadline - 1002.5) < 1e-6,
        "open fallback should recover frontmost focus with absolute deadline 1002.5 (got \(capturedDeadline))"
    )

    // 3. Persistent inability to focus fails closed after timeout without looping openFallback.
    actCalls = 0
    openCalls = 0
    fakeTime = 1000.0
    let stuckFront = activateOfficialWeChatWithHooks(
        isFrontmost: { false },
        activateCooperative: { actCalls += 1 },
        openFallback: { _ in openCalls += 1 },
        now: { fakeTime },
        sleepStep: { fakeTime += $0 }
    )
    try expect(!stuckFront && actCalls == 1 && openCalls == 1, "persistent focus failure must fail closed")

    // 4. Late poll resume at +3.9s of 4.0s deadline passes absolute deadline 1004.0 so
    //    both process launch latency (0.07s) and remaining polling (0.03s) share one budget.
    actCalls = 0
    openCalls = 0
    fakeTime = 1000.0
    capturedDeadline = -1.0
    var lateSleep = true
    let lateResult = activateOfficialWeChatWithHooks(
        isFrontmost: { false },
        activateCooperative: { actCalls += 1 },
        openFallback: { fallbackDeadline in
            openCalls += 1
            capturedDeadline = fallbackDeadline
            // Simulate 70ms proc.run() launch consuming the same monotonic deadline.
            fakeTime += 0.07
            let remainingAfterLaunch = max(0.0, fallbackDeadline - fakeTime)
            fakeTime += remainingAfterLaunch
        },
        now: { fakeTime },
        sleepStep: { step in
            if lateSleep {
                lateSleep = false
                fakeTime = 1003.9
            } else {
                fakeTime += step
            }
        }
    )
    try expect(
        !lateResult && actCalls == 1 && openCalls == 1 && abs(capturedDeadline - 1004.0) < 1e-6 && fakeTime <= 1004.0001,
        "openFallback must cap launch+wait to absolute deadline 1004.0 (got deadline=\(capturedDeadline), t=\(fakeTime))"
    )

    // 5. pumpRunLoop returns immediately on non-positive durations and actually
    //    pumps RunLoop.current callbacks on a positive polling duration (0 UI events).
    let pumpStart = ProcessInfo.processInfo.systemUptime
    pumpRunLoop(for: 0.0)
    pumpRunLoop(for: -1.0)
    try expect(
        ProcessInfo.processInfo.systemUptime - pumpStart < 0.5,
        "non-positive pumpRunLoop duration must return promptly"
    )
    var runLoopCallbackFired = false
    let testTimer = Timer(timeInterval: 0.01, repeats: false) { _ in
        runLoopCallbackFired = true
    }
    RunLoop.current.add(testTimer, forMode: .default)
    pumpRunLoop(for: 0.05)
    testTimer.invalidate()
    try expect(
        runLoopCallbackFired,
        "positive-duration pumpRunLoop must service queued RunLoop callbacks"
    )

    let output: [String: Any] = [
        "status": "PASS",
        "self_test": "PASS",
        "ui_events": 0,
    ]
    let json = try JSONSerialization.data(withJSONObject: output)
    if let text = String(data: json, encoding: .utf8) {
        print(text)
    }
}

func emitJSON(_ dict: [String: Any]) {
    if let data = try? JSONSerialization.data(withJSONObject: dict),
       let text = String(data: data, encoding: .utf8) {
        print(text)
    }
}

struct RunningWindow {
    let pid: Int32
    let number: Int
    let blocked: Bool
}

func inSlot<T>(_ end: Double, now: () -> Double = { Date().timeIntervalSince1970 },
               _ action: () -> T) throws -> T {
    guard end.isFinite, now() < end else {
        throw OpenerError.invalidWindow("window recovery slot expired")
    }
    return action()
}

func openRunningOnly(
    pid: Int32,
    read: () throws -> RunningWindow,
    controls: (Set<String>) throws -> [() throws -> Bool],
    settle: (TimeInterval) -> Void,
    opened: () -> WindowCandidate?
) throws -> WindowCandidate {
    let original = try read()
    let steps: [(Set<String>, TimeInterval)] = [
        (["发现", "Discover"], 1),
        (["小程序", "Mini Programs"], 1.5),
        ([trendProTitle], 0),
    ]
    for (labels, delay) in steps {
        let current = try read()
        guard current.pid == pid, current.number == original.number,
              original.pid == pid, !original.blocked, !current.blocked else {
            throw OpenerError.invalidWindow("bound WeChat window changed or is blocked")
        }
        let matches = try controls(labels)
        guard matches.count == 1, try matches[0]() else {
            throw OpenerError.invalidWindow("current control or its action is unverified")
        }
        settle(delay)
    }
    guard let target = opened() else {
        throw OpenerError.invalidWindow("mini-program open result is unknown")
    }
    return target
}

func axAttribute(_ element: AXUIElement, _ key: String) -> CFTypeRef? {
    var value: CFTypeRef?
    guard AXUIElementCopyAttributeValue(element, key as CFString, &value) == .success else {
        return nil
    }
    return value
}

func axBounds(_ element: AXUIElement) -> CGRect? {
    guard let position = axAttribute(element, kAXPositionAttribute),
          let size = axAttribute(element, kAXSizeAttribute),
          CFGetTypeID(position) == AXValueGetTypeID(),
          CFGetTypeID(size) == AXValueGetTypeID() else {
        return nil
    }
    var point = CGPoint.zero
    var extent = CGSize.zero
    guard AXValueGetValue(position as! AXValue, .cgPoint, &point),
          AXValueGetValue(size as! AXValue, .cgSize, &extent) else {
        return nil
    }
    return CGRect(origin: point, size: extent)
}

func runningOnlyMain(pid: Int32) throws -> WindowCandidate {
    let apps = NSRunningApplication.runningApplications(withBundleIdentifier: officialBundleID)
        .filter { $0.executableURL?.path == officialExecutable }
    let windows = liveWeChatWindows()
    let mains = windows.filter(isMainWeChatWindow)
    guard apps.count == 1, apps[0].processIdentifier == pid,
          NSWorkspace.shared.frontmostApplication?.processIdentifier == pid,
          !windows.contains(where: isLoginWeChatWindow),
          mains.count == 1, let main = mains.first, main.pid == pid,
          !windows.contains(where: { $0.layer == 0 && $0.name == trendProTitle }) else {
        throw OpenerError.invalidWindow("unique running official WeChat main window is unverified")
    }
    return main
}

func runningOnlyControls(pid: Int32, main: WindowCandidate, labels: Set<String>) throws -> [AXUIElement] {
    let app = AXUIElementCreateApplication(pid)
    AXUIElementSetMessagingTimeout(app, 0.25)
    guard let windows = axAttribute(app, kAXWindowsAttribute) as? [AXUIElement],
          windows.count == 1, let window = windows.first, axBounds(window) == main.bounds else {
        throw OpenerError.invalidWindow("unique current main-window controls are unreadable")
    }
    return try safeWindowControls(window, labels: labels)
}

func safeWindowControls(_ window: AXUIElement, labels: Set<String>) throws -> [AXUIElement] {
    guard axAttribute(window, kAXModalAttribute) as? Bool != true,
          let children = axAttribute(window, kAXChildrenAttribute) as? [AXUIElement],
          !children.isEmpty else {
        throw OpenerError.invalidWindow("logged-in main window controls are unreadable")
    }
    let blockedLabels = [
        "重新登录", "扫码登录", "安全验证", "账号异常", "账号冻结", "滑块验证", "好友验证",
        "security verification", "account warning", "account suspended", "captcha",
    ]
    let controlRoles: Set<String> = [kAXButtonRole, "AXLink", kAXRadioButtonRole, kAXMenuItemRole]
    var pending = children
    var matches: [AXUIElement] = []
    var visited = 0
    while let element = pending.popLast() {
        visited += 1
        guard visited <= 256,
              let role = axAttribute(element, kAXRoleAttribute) as? String,
              role != kAXSheetRole, role != "AXDialog" else {
            throw OpenerError.invalidWindow("current controls are blocked or unverified")
        }
        let names = Set([
            axAttribute(element, kAXTitleAttribute) as? String,
            axAttribute(element, kAXDescriptionAttribute) as? String,
        ].compactMap { $0 })
        guard !names.contains(where: { name in
            name == "登录" || name == "警告" || name == "Log In" || name == "Sign In"
                || blockedLabels.contains(where: name.lowercased().contains)
        }) else {
            throw OpenerError.invalidWindow("WeChat shows a login or safety prompt")
        }
        if controlRoles.contains(role) && !names.isDisjoint(with: labels) {
            matches.append(element)
        }
        if let descendants = axAttribute(element, kAXChildrenAttribute) as? [AXUIElement] {
            pending.append(contentsOf: descendants)
        }
    }
    return matches
}

func restoreRunningWindow(pid: Int32, targetPID: Int32, targetNumber: Int,
                          adjust: Bool, slotEnd: Double) throws {
    guard AXIsProcessTrusted(), CGPreflightScreenCaptureAccess() else {
        throw OpenerError.permissionDenied("readable official WeChat controls are required")
    }
    func currentTarget() throws -> WindowCandidate {
        let apps = NSRunningApplication.runningApplications(withBundleIdentifier: officialBundleID)
            .filter { $0.executableURL?.path == officialExecutable }
        let windows = liveWeChatWindows()
        let targets = windows.filter { $0.layer == 0 && $0.name == trendProTitle }
        guard apps.count == 1, apps[0].processIdentifier == pid,
              NSWorkspace.shared.frontmostApplication?.processIdentifier == pid,
              !windows.contains(where: isLoginWeChatWindow),
              targets.count == 1, let target = targets.first,
              target.pid == targetPID, target.windowNumber == targetNumber else {
            throw OpenerError.invalidWindow("bound official mini-program window is unverified")
        }
        return target
    }
    let target = try currentTarget()
    let app = AXUIElementCreateApplication(targetPID)
    AXUIElementSetMessagingTimeout(app, 0.25)
    let windows = axAttribute(app, kAXWindowsAttribute) as? [AXUIElement] ?? []
    let matches = windows.filter {
        axAttribute($0, kAXTitleAttribute) as? String == trendProTitle && axBounds($0) == target.bounds
    }
    guard matches.count == 1, let window = matches.first else {
        throw OpenerError.invalidWindow("unique mini-program controls are unreadable")
    }
    guard axAttribute(window, kAXModalAttribute) as? Bool != true,
          try currentTarget().bounds == target.bounds else {
        throw OpenerError.invalidWindow("mini-program window changed")
    }
    if adjust {
        guard isTrendProWindow(target), axAttribute(window, kAXMinimizedAttribute) as? Bool == false,
              try inSlot(slotEnd, {
                  AXUIElementSetAttributeValue(window, kAXMinimizedAttribute as CFString,
                                               kCFBooleanTrue)
              }) == .success else {
            throw OpenerError.invalidWindow("mini-program minimize outcome is unknown")
        }
        pumpRunLoop(for: 0.15)
        _ = try currentTarget()
        guard axAttribute(window, kAXMinimizedAttribute) as? Bool == true else {
            throw OpenerError.invalidWindow("minimized window is unverified")
        }
    }
    if axAttribute(window, kAXMinimizedAttribute) as? Bool == true {
        guard try inSlot(slotEnd, {
            AXUIElementSetAttributeValue(window, kAXMinimizedAttribute as CFString,
                                         kCFBooleanFalse)
        }) == .success else {
            throw OpenerError.invalidWindow("mini-program restore outcome is unknown")
        }
    } else {
        guard try inSlot(slotEnd, {
            AXUIElementPerformAction(window, kAXRaiseAction as CFString)
        }) == .success else {
            throw OpenerError.invalidWindow("mini-program raise outcome is unknown")
        }
    }
    pumpRunLoop(for: 0.15)
    guard try isTrendProWindow(currentTarget()) else {
        throw OpenerError.invalidWindow("mini-program restore is unverified")
    }
    emitJSON(["status": adjust ? "adjusted" : "raised", "window_number": targetNumber])
}

func runRunningOnly(pid: Int32, mainKey: String, slotEnd: Double) throws {
    guard AXIsProcessTrusted(), CGPreflightScreenCaptureAccess() else {
        throw OpenerError.permissionDenied("readable official WeChat controls are required")
    }
    let main = try runningOnlyMain(pid: pid)
    guard mainKey == "\(pid):\(main.windowNumber)" else {
        throw OpenerError.invalidWindow("main window changed since the observation")
    }
    let target = try openRunningOnly(
        pid: pid,
        read: {
            let current = try runningOnlyMain(pid: pid)
            return RunningWindow(pid: current.pid, number: current.windowNumber, blocked: false)
        },
        controls: { labels in
            let controls = try runningOnlyControls(pid: pid, main: main, labels: labels)
            return controls.map { control in
                return {
                    guard let fresh = try? runningOnlyMain(pid: pid),
                          fresh.windowNumber == main.windowNumber, fresh.bounds == main.bounds,
                          let current = try? runningOnlyControls(pid: pid, main: fresh, labels: labels),
                          current.count == 1, CFEqual(control, current[0]),
                          axAttribute(control, kAXEnabledAttribute) as? Bool == true,
                          let bounds = axBounds(control), !bounds.isEmpty,
                          fresh.bounds.contains(bounds),
                          topmostWindowAt(
                              point: CGPoint(x: bounds.midX, y: bounds.midY),
                              orderedWindows: allOnscreenWindows()
                          )?.windowNumber == fresh.windowNumber else {
                        return false
                    }
                    return try inSlot(slotEnd) {
                        AXUIElementPerformAction(control, kAXPressAction as CFString) == .success
                    }
                }
            }
        },
        settle: pumpRunLoop,
        opened: {
            let deadline = ProcessInfo.processInfo.systemUptime + 3
            while ProcessInfo.processInfo.systemUptime < deadline {
                guard NSWorkspace.shared.frontmostApplication?.processIdentifier == pid,
                      executablePathForPID(pid) == officialExecutable else { return nil }
                let windows = liveWeChatWindows()
                if windows.contains(where: isLoginWeChatWindow) { return nil }
                let targets = windows.filter { $0.layer == 0 && $0.name == trendProTitle }
                if targets.count > 1 { return nil }
                if let target = targets.first, isTrendProWindow(target) { return target }
                pumpRunLoop(for: 0.1)
            }
            return nil
        }
    )
    emitJSON(["status": "opened", "window_number": target.windowNumber])
}

func runningOnlySelfTest() throws {
    var counts: [String: Int] = [:]
    let tests = [
        "normal", "process_replaced", "main_gone", "duplicate", "challenge",
        "control_gone", "window_changed", "unknown_press", "unknown_open", "no_process",
    ]
    let target = WindowCandidate(
        layer: 0, owner: "WeChat", name: trendProTitle, pid: 44,
        windowNumber: 8, isOnscreen: true, bounds: .zero
    )
    for scenario in tests {
        var presses = 0
        let opened = try? openRunningOnly(
            pid: 44,
            read: {
                if scenario == "no_process" || (scenario == "main_gone" && presses == 1) {
                    throw OpenerError.invalidWindow("simulated main window missing")
                }
                return RunningWindow(
                    pid: scenario == "process_replaced" && presses == 1 ? 45 : 44,
                    number: scenario == "window_changed" && presses == 1 ? 9 : 7,
                    blocked: scenario == "challenge" && presses == 1
                )
            },
            controls: { _ in
                if scenario == "control_gone" && presses == 1 { return [] }
                let press = {
                    presses += 1
                    return !(scenario == "unknown_press" && presses == 3)
                }
                return scenario == "duplicate" && presses == 2 ? [press, press] : [press]
            },
            settle: { _ in },
            opened: { scenario == "unknown_open" ? nil : target }
        )
        try expect((opened != nil) == (scenario == "normal"), "restricted outcome: \(scenario)")
        counts[scenario] = presses
    }
    emitJSON(["status": "PASS", "ui_events": 0, "presses": counts])
}

func slotBoundarySelfTest() throws {
    var now = 9.0
    var pressed = 0
    let result = try? openRunningOnly(
        pid: 42, read: { RunningWindow(pid: 42, number: 8, blocked: false) },
        controls: { _ in [{ try inSlot(10, now: { now }) { pressed += 1; return true } }] },
        settle: { now += $0 }, opened: { nil }
    )
    var adjusted = 0
    var raised = 0
    now = 9
    try inSlot(10, now: { now }) { adjusted += 1 }
    now = 10
    _ = try? inSlot(10, now: { now }) { adjusted += 1 }
    _ = try? inSlot(10, now: { now }) { raised += 1 }
    try expect(result == nil, "expired open succeeded")
    emitJSON(["status": "PASS", "ui_events": 0, "open": pressed, "adjust": adjusted, "raise": raised])
}

func main() -> Int32 {
    var selfTest = false
    var dryRun = false
    var configPath: String? = nil
    var cliDiscover: RelativePoint? = nil
    var cliMiniPrograms: RelativePoint? = nil
    var cliPinned: RelativePoint? = nil
    var cliRecent: RelativePoint? = nil

    let args = Array(CommandLine.arguments.dropFirst())
    var idx = 0
    do {
        if args == ["--self-test-running-only"] {
            try runningOnlySelfTest()
            return 0
        }
        if args == ["--self-test-slot-boundary"] {
            try slotBoundarySelfTest()
            return 0
        }
        if args.count == 4, args[0] == "--running-pid", let pid = Int32(args[1]), pid > 0,
           let slotEnd = Double(args[3]) {
            try runRunningOnly(pid: pid, mainKey: args[2], slotEnd: slotEnd)
            return 0
        }
        if args.count == 4, ["--restore-running-window", "--adjust-running-window"].contains(args[0]),
           let pid = Int32(args[1]), pid > 0, let slotEnd = Double(args[3]) {
            let key = args[2].split(separator: ":")
            guard key.count == 2, let targetPID = Int32(key[0]), let number = Int(key[1]),
                  targetPID > 0, number > 0 else {
                throw OpenerError.invalidArguments("invalid mini-program window key")
            }
            try restoreRunningWindow(
                pid: pid, targetPID: targetPID, targetNumber: number,
                adjust: args[0] == "--adjust-running-window", slotEnd: slotEnd
            )
            return 0
        }
        while idx < args.count {
            let arg = args[idx]
            switch arg {
            case "--self-test":
                selfTest = true
                idx += 1
            case "--dry-run":
                dryRun = true
                idx += 1
            case "--config":
                guard idx + 1 < args.count else {
                    throw OpenerError.invalidArguments("missing value for --config")
                }
                configPath = args[idx + 1]
                idx += 2
            case "--discover":
                guard idx + 1 < args.count else {
                    throw OpenerError.invalidArguments("missing value for --discover")
                }
                cliDiscover = try parsePointString(args[idx + 1])
                idx += 2
            case "--mini-programs":
                guard idx + 1 < args.count else {
                    throw OpenerError.invalidArguments("missing value for --mini-programs")
                }
                cliMiniPrograms = try parsePointString(args[idx + 1])
                idx += 2
            case "--pinned":
                guard idx + 1 < args.count else {
                    throw OpenerError.invalidArguments("missing value for --pinned")
                }
                cliPinned = try parsePointString(args[idx + 1])
                idx += 2
            case "--recent":
                guard idx + 1 < args.count else {
                    throw OpenerError.invalidArguments("missing value for --recent")
                }
                cliRecent = try parsePointString(args[idx + 1])
                idx += 2
            default:
                throw OpenerError.invalidArguments("unknown argument: \(arg)")
            }
        }

        if selfTest {
            try runSelfTest()
            return 0
        }

        let defaultCfg = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent(".config/trend-animals/wechat-recovery.json").path
        let sequence = try resolveClickSequence(
            configPath: configPath,
            defaultConfigPath: defaultCfg,
            cliDiscover: cliDiscover,
            cliMiniPrograms: cliMiniPrograms,
            cliPinned: cliPinned,
            cliRecent: cliRecent
        )

        guard CGPreflightPostEventAccess() else {
            emitJSON([
                "status": "permission_denied",
                "reason": "CGPreflightPostEventAccess returned false",
            ])
            return 1
        }

        func earlyWindowResult(_ windows: [WindowCandidate], loginReason: String) -> Int32? {
            if let existing = findTrendProWindow(windows) {
                emitJSON([
                    "status": "already_open",
                    "window_number": existing.windowNumber,
                    "ui_events": 0,
                ])
                return 0
            }
            if shouldAbortForLoginWindow(windows) {
                emitJSON(["status": "login_required", "reason": loginReason, "ui_events": 0])
                return 1
            }
            return nil
        }

        let initialWindows = liveWeChatWindows()
        if let result = earlyWindowResult(initialWindows, loginReason: "WeChat login window is visible") {
            return result
        }

        var activeWindows = initialWindows
        var focused = false
        if !dryRun {
            activeWindows = ensureOfficialWeChatReady(
                initialWindows: initialWindows,
                isRunning: {
                    NSRunningApplication.runningApplications(withBundleIdentifier: officialBundleID)
                        .contains { $0.executableURL?.path == officialExecutable }
                },
                openBundle: { deadline in openOfficialWeChatBundle(deadlineUptime: deadline) },
                readWindows: liveWeChatWindows,
                now: { ProcessInfo.processInfo.systemUptime },
                sleepStep: { step in pumpRunLoop(for: step) }
            )
            let loginReason = "WeChat login window appeared after activation"
            if let result = earlyWindowResult(activeWindows, loginReason: loginReason) {
                return result
            }
            if findMainWindow(activeWindows) != nil {
                focused = activateOfficialWeChat(timeoutSeconds: 5.0)
                activeWindows = liveWeChatWindows()
                if let result = earlyWindowResult(activeWindows, loginReason: loginReason) {
                    return result
                }
            }
        }

        guard let mainWin = findMainWindow(activeWindows) else {
            emitJSON([
                "status": "main_window_not_found",
                "reason": "official WeChat main window (>=700x500) is not visible",
                "ui_events": 0,
            ])
            return 1
        }

        if dryRun {
            let planned = [
                ("discover", try resolveClickPoint(relative: sequence.discover, windowBounds: mainWin.bounds)),
                ("mini_programs", try resolveClickPoint(relative: sequence.miniPrograms, windowBounds: mainWin.bounds)),
                ("pinned_trend_pro", try resolveClickPoint(relative: sequence.pinnedTrendPro, windowBounds: mainWin.bounds)),
                ("recent_trend_pro", try resolveClickPoint(relative: sequence.recentTrendPro, windowBounds: mainWin.bounds)),
            ].map { ["step": $0.0, "x": $0.1.x, "y": $0.1.y] }
            emitJSON([
                "status": "dry_run",
                "frontmost": isOfficialWeChatFrontmost(),
                "window_number": mainWin.windowNumber,
                "planned_clicks": planned,
                "ui_events": 0,
            ])
            return 0
        }

        guard focused else {
            emitJSON([
                "status": "focus_lost",
                "reason": "unable to focus official com.tencent.xinWeChat",
                "ui_events": 0,
            ])
            return 1
        }

        raiseMainWeChatWindow(pid: mainWin.pid, targetBounds: mainWin.bounds)

        func clickStep(_ name: String, relative: RelativePoint) throws {
            guard isOfficialWeChatFrontmost() else {
                throw OpenerError.focusLost("focus drifted away from com.tencent.xinWeChat before \(name)")
            }
            guard let freshMain = findMainWindow(liveWeChatWindows()) else {
                throw OpenerError.invalidWindow("WeChat main window vanished before \(name)")
            }
            let screenPoint = try validateClickPreconditions(
                preflightAccess: CGPreflightPostEventAccess(),
                frontmostBundleID: NSWorkspace.shared.frontmostApplication?.bundleIdentifier,
                mainWindow: freshMain,
                relative: relative,
                orderedWindows: allOnscreenWindows()
            )
            try postLeftClick(at: screenPoint)
        }

        try clickStep("discover", relative: sequence.discover)
        usleep(1_000_000)
        try clickStep("mini_programs", relative: sequence.miniPrograms)
        usleep(1_500_000)
        try clickStep("pinned_trend_pro", relative: sequence.pinnedTrendPro)

        if let opened = pollTrendProWindow(timeoutSeconds: 3.0) {
            emitJSON([
                "status": "opened",
                "path": "pinned_trend_pro",
                "window_number": opened.windowNumber,
            ])
            return 0
        }

        try clickStep("recent_trend_pro", relative: sequence.recentTrendPro)
        if let opened = pollTrendProWindow(timeoutSeconds: 5.0) {
            emitJSON([
                "status": "opened",
                "path": "recent_trend_pro",
                "window_number": opened.windowNumber,
            ])
            return 0
        }

        emitJSON([
            "status": "window_not_found",
            "reason": "趋势动物Pro standalone window did not appear",
        ])
        return 1
    } catch {
        emitJSON([
            "status": "error",
            "reason": String(describing: error),
        ])
        return 1
    }
}

exit(main())
