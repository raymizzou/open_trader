"""Capture and locally Vision-verify WeChat desktop login QR windows."""

from __future__ import annotations

import argparse
import contextlib
import ctypes
import errno
import hashlib
import json
import math
import os
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Literal
from urllib.parse import urlsplit

WECHAT_APP = "/Applications/WeChat.app"
WECHAT_BUNDLE_ID = "com.tencent.xinWeChat"
WECHAT_EXECUTABLE = "/Applications/WeChat.app/Contents/MacOS/WeChat"
PS_CMD = ("/bin/ps", "-eo", "pid=,ppid=,comm=,args=")
FRAMEWORKS = Path("/System/Library/Frameworks")
MIN_MAIN_WIDTH = 700
MIN_MAIN_HEIGHT = 500
MIN_LOGIN_WIDTH = 150
MIN_LOGIN_HEIGHT = 150
WECHAT_NAMES = {"WeChat", "微信"}
CG_WINDOW_LIST_OPTION_ONSCREEN_ONLY = 1 << 0
CG_WINDOW_LIST_EXCLUDE_DESKTOP_ELEMENTS = 1 << 4
CG_WINDOW_LIST_OPTIONS = (
    CG_WINDOW_LIST_OPTION_ONSCREEN_ONLY
    | CG_WINDOW_LIST_EXCLUDE_DESKTOP_ELEMENTS
)
DESKTOP_LOGIN_HOSTS = {"login.weixin.qq.com", "login.wechat.com"}
DESKTOP_LOGIN_PATH_RE = re.compile(r"/(?:l|q)/[A-Za-z0-9_=-]{6,}")
WEIXIN_SHORT_PATH_RE = re.compile(r"/x/[A-Za-z0-9_=-]{6,}")
VISION_TIMEOUT_SECONDS = 30.0
MAX_FRAME_ANALYSIS_AGE = 5.0
SECURITY_CHALLENGE_MARKERS = (
    "滑块",
    "安全验证",
    "短信",
    "辅助验证",
    "好友验证",
    "限制登录",
    "封禁",
    "账号异常",
    "冻结",
    "验证码",
    "security verification",
    "captcha",
    "sms verification",
    "slider verification",
    "friend verification",
    "account frozen",
    "account banned",
)
ROUTINE_LOGIN_MARKERS = (
    "为了你的账号安全",
    "请重新登录",
    "仅传输文件",
    "扫码登录",
    "重新登录",
)

VISION_QR_SWIFT = """import Foundation
import Vision
import ImageIO

guard let path = CommandLine.arguments.dropFirst().first else {
    exit(2)
}
let url = URL(fileURLWithPath: path)
guard let source = CGImageSourceCreateWithURL(url as CFURL, nil),
      let cgImage = CGImageSourceCreateImageAtIndex(source, 0, nil) else {
    exit(3)
}
let qrRequest = VNDetectBarcodesRequest()
qrRequest.symbologies = [.qr]
let textRequest = VNRecognizeTextRequest()
textRequest.recognitionLanguages = ["zh-Hans", "en-US"]
textRequest.recognitionLevel = .accurate
let handler = VNImageRequestHandler(cgImage: cgImage, options: [:])
try handler.perform([qrRequest, textRequest])
let payloads = (qrRequest.results ?? []).compactMap { $0.payloadStringValue }
let textLines = (textRequest.results ?? []).compactMap {
    $0.topCandidates(1).first?.string
}
let out: [String: Any] = ["qr": payloads, "text": textLines]
let data = try JSONSerialization.data(withJSONObject: out)
if let text = String(data: data, encoding: .utf8) {
    print(text)
}
"""

TERMINATE_WECHAT_SWIFT = """import AppKit
import Foundation

guard CommandLine.arguments.count > 2 else {
    exit(2)
}
let mode = CommandLine.arguments[1]
guard mode == "graceful" || mode == "force" else {
    exit(2)
}
for pidStr in CommandLine.arguments.dropFirst(2) {
    guard let pid = Int32(pidStr), pid > 0,
          let app = NSRunningApplication(processIdentifier: pid) else {
        continue
    }
    guard app.bundleIdentifier == "com.tencent.xinWeChat",
          app.bundleURL?.standardizedFileURL.path == "/Applications/WeChat.app",
          app.executableURL?.standardizedFileURL.path
              == "/Applications/WeChat.app/Contents/MacOS/WeChat" else {
        continue
    }
    if mode == "force" {
        _ = app.forceTerminate()
    } else {
        _ = app.terminate()
    }
}
"""


QuickReloginOutcome = bool | Literal["security_challenge"]


QUICK_RELOGIN_SWIFT = r"""import AppKit
import ApplicationServices
import Foundation

let officialAppBundle = "/Applications/WeChat.app"
let securityChallengeExit: Int32 = 3
let challengeMarkers = [
    "滑块", "安全验证", "短信", "辅助验证", "好友验证", "限制登录", "封禁",
    "账号异常", "冻结", "验证码", "security verification", "captcha",
    "sms verification", "slider verification", "friend verification",
    "account frozen", "account banned"
]

func isChallenge(_ text: String) -> Bool {
    if challengeMarkers.contains(where: { text.localizedCaseInsensitiveContains($0) }) {
        return true
    }
    return text.range(
        of: #"\bsms\b"#, options: [.regularExpression, .caseInsensitive]
    ) != nil
}

func uptime() -> TimeInterval {
    ProcessInfo.processInfo.systemUptime
}

func pumpRunLoop(for duration: TimeInterval) {
    let deadline = uptime() + duration
    RunLoop.current.run(until: Date(timeIntervalSinceNow: duration))
    let remaining = deadline - uptime()
    if remaining > 0 { Thread.sleep(forTimeInterval: remaining) }
}

func officialApp(pid: Int32) -> NSRunningApplication? {
    guard let app = NSRunningApplication(processIdentifier: pid),
          app.bundleIdentifier == "com.tencent.xinWeChat",
          app.bundleURL?.standardizedFileURL.path == officialAppBundle,
          app.executableURL?.standardizedFileURL.path ==
              "/Applications/WeChat.app/Contents/MacOS/WeChat"
    else { return nil }
    return app
}

enum ActivationOutcome {
    case ready(Int32, CGRect), missing, securityChallenge
}

func loginWindow(wid: UInt32, allowedPIDs: Set<Int32>) -> ActivationOutcome {
    guard let windows = CGWindowListCopyWindowInfo(
        [.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID
    ) as? [[String: Any]] else { return .missing }
    return classifyLoginWindow(
        wid: wid, allowedPIDs: allowedPIDs, windows: windows,
        isOfficialPID: { officialApp(pid: $0) != nil }
    )
}

func classifyLoginWindow(
    wid: UInt32, allowedPIDs: Set<Int32>, windows: [[String: Any]],
    isOfficialPID: (Int32) -> Bool
) -> ActivationOutcome {
    let loginTitles = ["微信", "WeChat"]
    for window in windows {
        guard let pid = window[kCGWindowOwnerPID as String] as? Int32,
              allowedPIDs.contains(pid),
              let layer = window[kCGWindowLayer as String] as? Int, layer >= 0,
              let title = window[kCGWindowName as String] as? String,
              !title.isEmpty, !loginTitles.contains(title), title != "趋势动物Pro"
        else { continue }
        if isChallenge(title) { return .securityChallenge }
    }
    for window in windows {
        guard let pid = window[kCGWindowOwnerPID as String] as? Int32,
              allowedPIDs.contains(pid), isOfficialPID(pid),
              let layer = window[kCGWindowLayer as String] as? Int,
              let rawBounds = window[kCGWindowBounds as String] as? NSDictionary,
              let bounds = CGRect(dictionaryRepresentation: rawBounds)
        else { continue }
        if window[kCGWindowNumber as String] as? UInt32 == wid {
            guard layer == 0,
                  let title = window[kCGWindowName as String] as? String,
                  loginTitles.contains(title),
                  bounds.width >= 150, bounds.height >= 150,
                  bounds.width < 700 || bounds.height < 500
            else { return .missing }
            return .ready(pid, bounds)
        }
        if layer >= 0 && bounds.width >= 100 && bounds.height >= 80 {
            return .missing
        }
    }
    return .missing
}

func openOfficialWeChatBundle(deadline: TimeInterval) {
    guard uptime() < deadline else { return }
    let process = Process()
    process.executableURL = URL(fileURLWithPath: "/usr/bin/open")
    process.arguments = ["-a", officialAppBundle]
    process.standardOutput = FileHandle.nullDevice
    process.standardError = FileHandle.nullDevice
    do {
        try process.run()
    } catch {
        return
    }
    while process.isRunning {
        let remaining = deadline - uptime()
        if remaining <= 0 { break }
        pumpRunLoop(for: min(0.05, remaining))
    }
    if process.isRunning { process.terminate() }
}

func activateLoginWeChatWithHooks(
    isFrontmost: () -> Bool,
    verifyLoginWindow: () -> ActivationOutcome,
    activateCooperative: () -> Void,
    openFallback: (TimeInterval) -> Void,
    now: () -> TimeInterval,
    sleepStep: (TimeInterval) -> Void,
    timeoutSeconds: TimeInterval = 3.0,
    fallbackDelaySeconds: TimeInterval = 0.5,
    pollIntervalSeconds: TimeInterval = 0.1,
    maxFallbackTimeoutSeconds: TimeInterval = 1.5
) -> ActivationOutcome {
    if isFrontmost() { return verifyLoginWindow() }
    let start = now()
    let deadline = start + timeoutSeconds
    let fallbackAt = start + fallbackDelaySeconds
    activateCooperative()
    var fallbackRan = false
    while true {
        let frontmost = isFrontmost()
        let verified = verifyLoginWindow()
        guard case .ready = verified else { return verified }
        if frontmost { return verified }

        let current = now()
        guard current < deadline else { return .missing }
        if !fallbackRan && current >= fallbackAt {
            fallbackRan = true
            openFallback(min(deadline, current + maxFallbackTimeoutSeconds))
            continue
        }
        var nextPoll = min(deadline, current + pollIntervalSeconds)
        if !fallbackRan && current < fallbackAt { nextPoll = min(nextPoll, fallbackAt) }
        guard nextPoll > current else { return .missing }
        sleepStep(nextPoll - current)
    }
}

func topmostWindowAt(_ point: CGPoint) -> UInt32? {
    guard let windows = CGWindowListCopyWindowInfo(
        [.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID
    ) as? [[String: Any]] else { return nil }
    return windows.first {
        guard let alpha = $0[kCGWindowAlpha as String] as? Double, alpha > 0,
              let layer = $0[kCGWindowLayer as String] as? Int, layer >= 0,
              let rawBounds = $0[kCGWindowBounds as String] as? NSDictionary,
              let bounds = CGRect(dictionaryRepresentation: rawBounds)
        else { return false }
        return bounds.contains(point)
    }?[kCGWindowNumber as String] as? UInt32
}

func attribute(_ element: AXUIElement, _ name: String) -> CFTypeRef? {
    var value: CFTypeRef?
    guard AXUIElementCopyAttributeValue(element, name as CFString, &value)
        == .success else { return nil }
    return value
}

func boundsOf(_ element: AXUIElement) -> CGRect? {
    guard let position = attribute(element, kAXPositionAttribute),
          let size = attribute(element, kAXSizeAttribute),
          CFGetTypeID(position) == AXValueGetTypeID(),
          CFGetTypeID(size) == AXValueGetTypeID() else { return nil }
    var point = CGPoint.zero
    var extent = CGSize.zero
    guard AXValueGetValue(position as! AXValue, .cgPoint, &point),
          AXValueGetValue(size as! AXValue, .cgSize, &extent) else { return nil }
    return CGRect(origin: point, size: extent)
}

protocol LoginNode {
    var role: String? { get }
    var labels: [String] { get }
    var frame: CGRect? { get }
    var actions: (AXError, [String]) { get }
    var children: [Self] { get }
}

struct AXLoginNode: LoginNode {
    let element: AXUIElement
    var role: String? { attribute(element, kAXRoleAttribute) as? String }
    var labels: [String] {
        [kAXTitleAttribute, kAXDescriptionAttribute, kAXValueAttribute]
            .compactMap { attribute(element, $0) as? String }
    }
    var frame: CGRect? { boundsOf(element) }
    var actions: (AXError, [String]) {
        var names: CFArray?
        let status = AXUIElementCopyActionNames(element, &names)
        return (status, names as? [String] ?? [])
    }
    var children: [AXLoginNode] {
        let elements = attribute(element, kAXChildrenAttribute) as? [AXUIElement] ?? []
        return elements.map { AXLoginNode(element: $0) }
    }
}

struct LoginControl<Node: LoginNode> {
    let node: Node
    let role: String
    let frame: CGRect
    let labels: [String]
    var pressNode: Node?
    var actionReadable: Bool
    var canPress: Bool { pressNode != nil }
    var actionNode: Node { pressNode ?? node }
}

let switchLabels = ["切换账号", "switch account"]
let cancelLabels = ["取消", "cancel"]
let allowedLabels = switchLabels + ["进入微信"] + cancelLabels

enum PressResult {
    case pressed, missing, blocked, securityChallenge

    var exitCode: Int32 {
        switch self {
        case .pressed: return 0
        case .missing, .blocked: return 1
        case .securityChallenge: return securityChallengeExit
        }
    }
}

enum LoginFailure: Error {
    case blocked, securityChallenge

    var pressResult: PressResult {
        self == .securityChallenge ? .securityChallenge : .blocked
    }
}

func loginControls<Node: LoginNode>(
    in window: Node, bounds: CGRect
) -> Result<[LoginControl<Node>], LoginFailure> {
    var pending: [(Node, Int?)] = [(window, nil)]
    var matches: [LoginControl<Node>] = []
    let controlBounds = bounds.insetBy(dx: -2.0, dy: -2.0)
    var visited = 0
    while let (node, ancestorButtonIndex) = pending.popLast() {
        visited += 1
        guard visited <= 512 else { return .failure(.blocked) }
        let labels = node.labels
        if labels.contains(where: isChallenge) { return .failure(.securityChallenge) }
        let normalized = labels
            .map { $0.trimmingCharacters(in: .whitespacesAndNewlines).lowercased() }
            .filter { allowedLabels.contains($0) }
        var childButtonIndex = ancestorButtonIndex
        if !normalized.isEmpty,
           let role = node.role, [kAXButtonRole, kAXStaticTextRole].contains(role),
           let frame = node.frame, !frame.isEmpty, controlBounds.contains(frame) {
            let (status, actions) = node.actions
            let actionReadable = [.success, .actionUnsupported].contains(status)
            let canPress = status == .success && actions.contains(kAXPressAction)
            var remainingLabels = normalized
            if role == kAXStaticTextRole, let index = ancestorButtonIndex,
               matches[index].frame.insetBy(dx: -2.0, dy: -2.0).contains(frame) {
                let ancestorLabels = matches[index].labels
                remainingLabels.removeAll(where: ancestorLabels.contains)
                if remainingLabels.count < normalized.count,
                   !matches[index].canPress, canPress {
                    matches[index].pressNode = node
                    matches[index].actionReadable = true
                }
            }
            if !remainingLabels.isEmpty {
                if role == kAXButtonRole { childButtonIndex = matches.count }
                matches.append(LoginControl(
                    node: node, role: role, frame: frame,
                    labels: remainingLabels, pressNode: canPress ? node : nil,
                    actionReadable: actionReadable
                ))
            }
        }
        pending.append(contentsOf: node.children.map { ($0, childButtonIndex) })
    }
    return .success(matches)
}

enum TargetResolution<Node: LoginNode> {
    case target(LoginControl<Node>), missing, blocked, securityChallenge
}

func resolveUniqueTarget<Node: LoginNode>(
    _ labels: [String], in window: Node, bounds: CGRect
) -> TargetResolution<Node> {
    let controls: [LoginControl<Node>]
    switch loginControls(in: window, bounds: bounds) {
    case .failure(let failure):
        return failure == .securityChallenge ? .securityChallenge : .blocked
    case .success(let matches): controls = matches
    }
    let matching = controls.filter { $0.labels.contains(where: labels.contains) }
    var candidates = matching.filter { $0.role == kAXButtonRole }
    let buttonIndices = candidates.indices
    for control in matching where control.role == kAXStaticTextRole {
        let containingButtons = buttonIndices.filter { index in
            let button = candidates[index]
            return button.frame.insetBy(dx: -2.0, dy: -2.0).contains(control.frame)
                && button.labels.contains { label in
                    labels.contains(label) && control.labels.contains(label)
                }
        }
        if containingButtons.count == 1, let index = containingButtons.first {
            if !candidates[index].canPress, control.canPress {
                candidates[index].pressNode = control.pressNode
                candidates[index].actionReadable = true
            }
        } else {
            candidates.append(control)
        }
    }
    guard candidates.count <= 1 else { return .blocked }
    guard let target = candidates.first else { return .missing }
    guard target.canPress || target.actionReadable else { return .blocked }
    return .target(target)
}

func pressControl<Node: LoginNode>(
    _ labels: [String],
    in windowProvider: () -> Node,
    bounds: CGRect,
    verifyTarget: (Node, CGPoint?) -> Result<CGRect, LoginFailure>,
    performAXPress: (Node) -> Bool,
    moveCursor: (CGPoint) -> Bool,
    hoverWait: () -> Void,
    postMouseDownUp: (CGPoint) -> Bool
) -> PressResult {
    guard !labels.isEmpty, labels.allSatisfy(allowedLabels.contains)
    else { return .blocked }
    let target: LoginControl<Node>
    switch resolveUniqueTarget(labels, in: windowProvider(), bounds: bounds) {
    case .target(let resolved): target = resolved
    case .missing: return .missing
    case .blocked: return .blocked
    case .securityChallenge: return .securityChallenge
    }
    let initialFrame: CGRect
    switch verifyTarget(target.actionNode, nil) {
    case .failure(let failure): return failure.pressResult
    case .success(let frame): initialFrame = frame
    }
    if target.canPress {
        return performAXPress(target.actionNode) ? .pressed : .blocked
    }
    let point = CGPoint(x: initialFrame.midX, y: initialFrame.midY)
    guard moveCursor(point) else { return .blocked }
    hoverWait()
    let refreshedTarget: LoginControl<Node>
    switch resolveUniqueTarget(labels, in: windowProvider(), bounds: bounds) {
    case .target(let resolved): refreshedTarget = resolved
    case .missing, .blocked: return .blocked
    case .securityChallenge: return .securityChallenge
    }
    guard closeBounds(refreshedTarget.frame, target.frame) else { return .blocked }
    switch verifyTarget(refreshedTarget.actionNode, point) {
    case .failure(let failure): return failure.pressResult
    case .success(let refreshedFrame):
        guard closeBounds(refreshedFrame, initialFrame), refreshedFrame.contains(point)
        else { return .blocked }
        return postMouseDownUp(point) ? .pressed : .blocked
    }
}

func closeBounds(_ a: CGRect, _ b: CGRect) -> Bool {
    abs(a.minX - b.minX) <= 2 && abs(a.minY - b.minY) <= 2
        && abs(a.width - b.width) <= 2 && abs(a.height - b.height) <= 2
}

func press(
    _ labels: [String], pid: Int32, bounds: CGRect, wid: UInt32,
    verifyLoginWindow: () -> ActivationOutcome
) -> PressResult {
    func verifiedBounds() -> Result<CGRect, LoginFailure> {
        switch verifyLoginWindow() {
        case .securityChallenge: return .failure(.securityChallenge)
        case .ready(let verifiedPID, let currentBounds) where
            verifiedPID == pid && closeBounds(currentBounds, bounds)
            && NSWorkspace.shared.frontmostApplication?.processIdentifier == pid:
            return .success(currentBounds)
        default: return .failure(.blocked)
        }
    }
    if case .failure(let failure) = verifiedBounds() { return failure.pressResult }

    let app = AXUIElementCreateApplication(pid)
    AXUIElementSetMessagingTimeout(app, 0.25)
    guard let windows = attribute(app, kAXWindowsAttribute) as? [AXUIElement]
    else { return .blocked }
    let positioned = windows.compactMap { element in
        boundsOf(element).map { (element, $0) }
    }
    let exact = positioned.filter { $0.1 == bounds }
    let matching = exact.isEmpty
        ? positioned.filter { closeBounds($0.1, bounds) } : exact
    guard matching.count == 1, let (window, _) = matching.first else { return .blocked }
    _ = AXUIElementPerformAction(window, kAXRaiseAction as CFString)

    return pressControl(
        labels, in: { AXLoginNode(element: window) }, bounds: bounds,
        verifyTarget: { node, clickPoint in
            verifiedBounds().flatMap { currentBounds in
                guard let frame = node.frame, !frame.isEmpty,
                      currentBounds.insetBy(dx: -2.0, dy: -2.0).contains(frame)
                else { return .failure(.blocked) }
                let point = clickPoint ?? CGPoint(x: frame.midX, y: frame.midY)
                guard topmostWindowAt(point) == wid else { return .failure(.blocked) }
                return .success(frame)
            }
        },
        performAXPress: { node in
            AXUIElementPerformAction(node.element, kAXPressAction as CFString)
                == .success
        },
        moveCursor: moveLoginCursor,
        hoverWait: { usleep(50_000) },
        postMouseDownUp: postLoginMouseDownUp
    )
}

func moveLoginCursor(to point: CGPoint) -> Bool {
    guard let move = CGEvent(
        mouseEventSource: nil, mouseType: .mouseMoved,
        mouseCursorPosition: point, mouseButton: .left
    ) else { return false }
    move.post(tap: .cghidEventTap)
    return true
}

func postLoginMouseDownUp(at point: CGPoint) -> Bool {
    guard let down = CGEvent(
            mouseEventSource: nil, mouseType: .leftMouseDown,
            mouseCursorPosition: point, mouseButton: .left
          ),
          let up = CGEvent(
            mouseEventSource: nil, mouseType: .leftMouseUp,
            mouseCursorPosition: point, mouseButton: .left
          )
    else { return false }
    down.post(tap: .cghidEventTap)
    usleep(50_000)
    up.post(tap: .cghidEventTap)
    return true
}

func performLoginAction(
    _ action: String, press: ([String]) -> PressResult, wait: () -> Void
) -> PressResult {
    if action == "enter_wechat" { return press(["进入微信"]) }
    let firstSwitch = press(switchLabels)
    guard firstSwitch == .missing else { return firstSwitch }
    let cancel = press(cancelLabels)
    guard cancel == .pressed else { return cancel }
    for _ in 0..<8 {
        wait()
        let result = press(switchLabels)
        if result != .missing { return result }
    }
    return .missing
}

struct TestLoginNode: LoginNode {
    var role: String?
    var labels: [String] = []
    var frame: CGRect?
    var actions: (AXError, [String]) = (.success, [kAXRaiseAction])
    var children: [TestLoginNode] = []
}

func runSelfTest() {
    let bounds = CGRect(x: 100, y: 100, width: 500, height: 400)

    func text(_ label: String, y: CGFloat) -> TestLoginNode {
        TestLoginNode(
            role: kAXStaticTextRole, labels: [label],
            frame: CGRect(x: 230, y: y + 4, width: 80, height: 20)
        )
    }
    func button(_ label: String, y: CGFloat) -> TestLoginNode {
        TestLoginNode(
            role: kAXButtonRole, labels: [label],
            frame: CGRect(x: 200, y: y, width: 140, height: 28),
            children: [text(label, y: y)]
        )
    }
    let enter = button("进入微信", y: 200)
    let change = button("切换账号", y: 250)
    let routine = TestLoginNode(children: [
        enter, change, button("仅传输文件", y: 300)
    ])
    guard case .success(let controls) = loginControls(in: routine, bounds: bounds)
    else {
        preconditionFailure("routine controls are blocked")
    }
    precondition(controls.count == 2 && controls.allSatisfy {
        $0.role == kAXButtonRole && !$0.canPress
    }, "Qt text children must not become controls")

    var clicks: [CGPoint] = []
    var moves: [CGPoint] = []
    func fakePress(
        _ labels: [String], in windowProvider: () -> TestLoginNode,
        verify: ((TestLoginNode, CGPoint?) -> Result<CGRect, LoginFailure>)? = nil,
        onAXPress: (TestLoginNode) -> Bool = { _ in
            preconditionFailure("unexpected AXPress")
        },
        hover: () -> Void = {},
        onClick: (() -> Void)? = nil
    ) -> PressResult {
        pressControl(
            labels, in: windowProvider, bounds: bounds,
            verifyTarget: verify ?? { node, _ in
                guard let frame = node.frame else { return .failure(.blocked) }
                return .success(frame)
            },
            performAXPress: onAXPress,
            moveCursor: { point in
                moves.append(point)
                return true
            },
            hoverWait: hover,
            postMouseDownUp: { point in
                clicks.append(point)
                onClick?()
                return true
            }
        )
    }
    let enterPoint = CGPoint(x: 270, y: 214)
    let changePoint = CGPoint(x: 270, y: 264)
    precondition(fakePress(["进入微信"], in: { routine }) == .pressed)
    precondition(clicks == [enterPoint])
    clicks.removeAll()
    precondition(fakePress(switchLabels, in: { routine }) == .pressed)
    precondition(clicks == [changePoint])

    clicks.removeAll()
    var phoneScreen = TestLoginNode(children: [button("取消", y: 200)])
    let switched = performLoginAction(
        "switch_to_qr",
        press: { labels in
            fakePress(labels, in: { phoneScreen }, onClick: {
                if labels == cancelLabels {
                    phoneScreen = TestLoginNode(children: [change])
                }
            })
        },
        wait: {}
    )
    precondition(switched == .pressed && clicks == [enterPoint, changePoint])

    clicks.removeAll()
    let ambiguousButtons = TestLoginNode(children: [change, button("切换账号", y: 300)])
    let ambiguousText = TestLoginNode(children: [
        text("切换账号", y: 250), text("切换账号", y: 300)
    ])
    precondition(fakePress(switchLabels, in: { ambiguousButtons }) == .blocked)
    precondition(fakePress(switchLabels, in: { ambiguousText }) == .blocked)
    precondition(clicks.isEmpty)

    var axPresses: [TestLoginNode] = []
    func recordAXPress(_ node: TestLoginNode) -> Bool {
        axPresses.append(node)
        return true
    }
    moves.removeAll()
    var pressableChange = change
    pressableChange.actions = (.success, [kAXPressAction])
    let mixedButtons = TestLoginNode(children: [
        pressableChange, button("切换账号", y: 300)
    ])
    let mixedResult = fakePress(
        switchLabels, in: { mixedButtons }, onAXPress: recordAXPress
    )
    precondition(mixedResult == .blocked)
    precondition(axPresses.isEmpty && moves.isEmpty && clicks.isEmpty)

    var unreadableChange = button("切换账号", y: 300)
    unreadableChange.actions = (.cannotComplete, [])
    for window in [
        TestLoginNode(children: [pressableChange, unreadableChange]),
        TestLoginNode(children: [unreadableChange])
    ] {
        let result = fakePress(switchLabels, in: { window }, onAXPress: recordAXPress)
        precondition(result == .blocked, "unreadable controls must block presses")
        precondition(axPresses.isEmpty && moves.isEmpty && clicks.isEmpty)
    }

    var pressableText = text("切换账号", y: 250)
    pressableText.actions = (.success, [kAXPressAction])
    var buttonWithPressableText = change
    buttonWithPressableText.children = [pressableText]
    for window in [
        TestLoginNode(children: [buttonWithPressableText]),
        TestLoginNode(children: [change, pressableText])
    ] {
        axPresses.removeAll()
        let result = fakePress(switchLabels, in: { window }, onAXPress: recordAXPress)
        precondition(result == .pressed)
        precondition(axPresses.count == 1 && axPresses.first?.role == kAXStaticTextRole)
        precondition(axPresses.first?.frame == pressableText.frame)
        precondition(moves.isEmpty && clicks.isEmpty)
    }

    let hoverOutcomes: [(Result<CGRect, LoginFailure>, PressResult)] = [
        (.failure(.blocked), .blocked),
        (.success(CGRect(x: 200, y: 260, width: 140, height: 28)), .blocked),
        (.failure(.securityChallenge), .securityChallenge)
    ]
    for (afterHover, expected) in hoverOutcomes {
        var hovered = false
        moves.removeAll()
        let result = fakePress(
            switchLabels, in: { routine },
            verify: { node, clickPoint in
                if hovered {
                    precondition(clickPoint == changePoint)
                    return afterHover
                }
                precondition(clickPoint == nil)
                guard let frame = node.frame else { return .failure(.blocked) }
                return .success(frame)
            },
            hover: { hovered = true }
        )
        precondition(result == expected)
        if expected == .securityChallenge { precondition(result.exitCode == 3) }
        precondition(hovered && moves == [changePoint] && clicks.isEmpty)
    }
    let hoverAdditions: [(TestLoginNode, PressResult)] = [
        (text("安全验证", y: 180), .securityChallenge),
        (button("切换账号", y: 300), .blocked)
    ]
    for (addedControl, expected) in hoverAdditions {
        var dynamicWindow = routine
        axPresses.removeAll()
        moves.removeAll()
        let result = fakePress(
            switchLabels, in: { dynamicWindow }, onAXPress: recordAXPress,
            hover: { dynamicWindow.children.append(addedControl) }
        )
        precondition(result == expected)
        if expected == .securityChallenge { precondition(result.exitCode == 3) }
        precondition(axPresses.isEmpty && moves == [changePoint] && clicks.isEmpty)
    }
    for label in ["安全验证", "滑块"] {
        var challengedButton = change
        challengedButton.children.append(text(label, y: 250))
        let challenged = TestLoginNode(children: [challengedButton])
        let result = fakePress(switchLabels, in: { challenged })
        precondition(result == .securityChallenge && result.exitCode == 3)
        precondition(clicks.isEmpty)
    }

    func windowInfo(id: UInt32, title: String, frame: CGRect) -> [String: Any] {
        [
            kCGWindowNumber as String: id,
            kCGWindowOwnerPID as String: Int32(42),
            kCGWindowName as String: title,
            kCGWindowLayer as String: 0,
            kCGWindowBounds as String: frame.dictionaryRepresentation
        ]
    }
    let login = windowInfo(id: 1, title: "WeChat", frame: bounds)
    let smallFrame = CGRect(x: 150, y: 110, width: 66, height: 20)
    let sms = windowInfo(id: 2, title: "SMS", frame: smallFrame)
    let cosmos = windowInfo(id: 2, title: "cosmos", frame: smallFrame)
    func classify(_ windows: [[String: Any]]) -> ActivationOutcome {
        classifyLoginWindow(
            wid: 1, allowedPIDs: [42], windows: windows, isOfficialPID: { $0 == 42 }
        )
    }
    guard case .securityChallenge = classify([login, sms]) else {
        preconditionFailure("small SMS challenge should take precedence")
    }
    guard case .ready(42, bounds) = classify([cosmos, login]) else {
        preconditionFailure("SMS should match a standalone word")
    }

    var time = 0.0
    var frontmost = true
    var activateCalls = 0
    var fallbackTimes: [TimeInterval] = []
    func activate(
        openBringsForward: Bool, verify: (() -> ActivationOutcome)? = nil
    ) -> ActivationOutcome {
        activateLoginWeChatWithHooks(
            isFrontmost: { frontmost },
            verifyLoginWindow: verify ?? { .ready(42, bounds) },
            activateCooperative: { activateCalls += 1 },
            openFallback: { deadline in
                fallbackTimes.append(time)
                precondition(abs(deadline - (time + 1.5)) < 0.000_001)
                frontmost = openBringsForward
            },
            now: { time },
            sleepStep: { time += $0 }
        )
    }
    guard case .ready(42, bounds) = activate(openBringsForward: false) else {
        preconditionFailure("already-frontmost login should be ready")
    }
    precondition(activateCalls == 0 && fallbackTimes.isEmpty && time == 0)

    frontmost = false
    guard case .ready(42, bounds) = activate(openBringsForward: true) else {
        preconditionFailure("LaunchServices fallback should recover focus")
    }
    precondition(activateCalls == 1 && fallbackTimes == [0.5] && time == 0.5)

    frontmost = false
    time = 0
    activateCalls = 0
    fallbackTimes.removeAll()
    guard case .missing = activate(openBringsForward: false) else {
        preconditionFailure("activation should fail closed when focus is unavailable")
    }
    precondition(activateCalls == 1 && fallbackTimes == [0.5] && time == 3.0)

    time = 0
    fallbackTimes.removeAll()
    let missing = activate(openBringsForward: true, verify: { classify([]) })
    guard case .missing = missing else {
        preconditionFailure("missing login window should stop activation")
    }
    precondition(time == 0 && fallbackTimes.isEmpty)
    guard case .missing = activate(openBringsForward: true, verify: {
        classify(time == 0 ? [login] : [])
    }) else {
        preconditionFailure("disappearing login window should stop activation")
    }
    precondition(time == 0.1 && fallbackTimes.isEmpty)

    time = 0
    guard case .securityChallenge = activate(openBringsForward: true, verify: {
        classify(time == 0 ? [login] : [sms, login])
    }) else {
        preconditionFailure("SMS appearing during activation should stop activation")
    }
    precondition(time == 0.1 && fallbackTimes.isEmpty)

    moves.removeAll()
    axPresses.removeAll()
    var cancel = button("取消", y: 200)
    cancel.actions = (.success, [kAXPressAction])
    let cancelWindow = TestLoginNode(children: [cancel])
    var smsVisible = false
    let challengedSwitch = performLoginAction(
        "switch_to_qr",
        press: { labels in
            if case .securityChallenge = classify(smsVisible ? [sms, login] : [login]) {
                return .securityChallenge
            }
            return fakePress(labels, in: { cancelWindow }, onAXPress: { node in
                smsVisible = true
                return recordAXPress(node)
            })
        },
        wait: {}
    )
    precondition(challengedSwitch == .securityChallenge)
    precondition(challengedSwitch.exitCode == 3)
    precondition(axPresses.count == 1 && axPresses.first?.labels == ["取消"])
    precondition(moves.isEmpty && clicks.isEmpty && fallbackTimes.isEmpty)
    print("PASS ui_events=0")
}

func runLive(action: String, wid: UInt32, allowedPIDs: Set<Int32>) -> Int32 {
    func verifyLoginWindow() -> ActivationOutcome {
        loginWindow(wid: wid, allowedPIDs: allowedPIDs)
    }
    let pid: Int32
    switch verifyLoginWindow() {
    case .ready(let verifiedPID, _): pid = verifiedPID
    case .missing: return 1
    case .securityChallenge: return securityChallengeExit
    }
    guard let app = officialApp(pid: pid) else { return 1 }

    let outcome = activateLoginWeChatWithHooks(
        isFrontmost: {
            NSWorkspace.shared.frontmostApplication?.processIdentifier == pid
        },
        verifyLoginWindow: verifyLoginWindow,
        activateCooperative: { _ = app.activate(options: []) },
        openFallback: { openOfficialWeChatBundle(deadline: $0) },
        now: uptime,
        sleepStep: { pumpRunLoop(for: $0) }
    )
    if case .securityChallenge = outcome { return securityChallengeExit }
    guard case .ready(let verifiedPID, let bounds) = outcome, verifiedPID == pid
    else { return 1 }
    return performLoginAction(
        action,
        press: {
            press(
                $0, pid: pid, bounds: bounds, wid: wid,
                verifyLoginWindow: verifyLoginWindow
            )
        },
        wait: { pumpRunLoop(for: 0.15) }
    ).exitCode
}

let args = CommandLine.arguments
if Array(args.dropFirst()) == ["--self-test"] {
    runSelfTest()
    exit(0)
}
guard args.count >= 4, let wid = UInt32(args[2]), CGPreflightPostEventAccess(),
      ["enter_wechat", "switch_to_qr"].contains(args[1]) else { exit(1) }
let allowedPIDs = Set(args.dropFirst(3).compactMap { Int32($0) })
exit(runLive(action: args[1], wid: wid, allowedPIDs: allowedPIDs))
"""


class CaptureFrameUnavailable(OSError):
    """Raised when screencapture completes without a readable regular image frame."""


class _ProbeRetryDeadlineExceeded(Exception):
    """Raised when process probe retries reach the caller login deadline."""


class _StageCleanupError(OSError):
    """Raised when a staged screenshot or stage directory cannot be removed."""

    def __init__(self, message: str, *, unwinding: bool = False) -> None:
        super().__init__(message)
        self.unwinding = unwinding


@dataclass(frozen=True)
class CaptureResult:
    status: str
    output_path: str | None = None
    window_id: int | None = None
    qr_verified: bool = False
    qr_host: str | None = None
    restarts: int = 0
    reason: str | None = None


@dataclass(frozen=True)
class LoginWaitResult:
    status: str
    window_id: int | None = None
    width: float | None = None
    height: float | None = None
    elapsed: float = 0.0
    reason: str | None = None


class _CGRect(ctypes.Structure):
    _fields_ = [
        ("x", ctypes.c_double),
        ("y", ctypes.c_double),
        ("width", ctypes.c_double),
        ("height", ctypes.c_double),
    ]


def _macos_executable(pid: int) -> str | None:
    proc_pidpath = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True).proc_pidpath
    proc_pidpath.argtypes = [ctypes.c_int, ctypes.c_void_p, ctypes.c_uint]
    proc_pidpath.restype = ctypes.c_int
    buf = ctypes.create_string_buffer(4096)
    ctypes.set_errno(0)
    if proc_pidpath(pid, buf, len(buf)) > 0:
        return os.fsdecode(buf.value)
    err = ctypes.get_errno()
    if err == errno.ESRCH:
        return None
    raise OSError(err, "process identity lookup failed")


def _macos_framework(name: str) -> ctypes.CDLL:
    if sys.platform != "darwin":
        raise OSError("macOS framework unavailable")
    return ctypes.CDLL(str(FRAMEWORKS / f"{name}.framework" / name))


def preflight_screen_capture() -> bool:
    preflight = _macos_framework("CoreGraphics").CGPreflightScreenCaptureAccess
    preflight.argtypes = []
    preflight.restype = ctypes.c_bool
    return bool(preflight())


def wechat_processes(
    run_ps: Callable[..., subprocess.CompletedProcess],
    timeout: float = 3.0,
    *,
    native_macos: bool | None = None,
) -> tuple[set[int], set[int]]:
    """Return (root_pids, family_pids) for official WeChat processes."""
    if native_macos is None:
        native_macos = sys.platform == "darwin"
    result = run_ps(
        list(PS_CMD),
        capture_output=True,
        stdin=subprocess.DEVNULL,
        check=True,
        timeout=timeout,
    )
    if result.returncode:
        raise OSError("process table unavailable")
    output = result.stdout
    if isinstance(output, bytes):
        output = output.decode(errors="replace")
    parents: dict[int, int] = {}
    roots: set[int] = set()
    lookup_failed = False
    for row in output.splitlines():
        fields = row.split(None, 3)
        if len(fields) < 3:
            continue
        pid, parent = map(int, fields[:2])
        parents[pid] = parent
        command = fields[2]
        if native_macos:
            if command != "WeChat" and not (
                len(command) >= 15 and WECHAT_EXECUTABLE.startswith(command)
            ):
                continue
            try:
                resolved = _macos_executable(pid)
            except OSError:
                lookup_failed = True
                continue
            if resolved is None:
                continue
            command = resolved
        if command == WECHAT_EXECUTABLE:
            roots.add(pid)
    if not roots and lookup_failed:
        raise OSError("process identity lookup failed")
    children: dict[int, list[int]] = {}
    for pid, parent in parents.items():
        children.setdefault(parent, []).append(pid)
    family = set(roots)
    pending = list(roots)
    while pending:
        for child in children.get(pending.pop(), ()):
            if child not in family:
                family.add(child)
                pending.append(child)
    return roots, family


def _probe_wechat_processes(
    run_ps: Callable[..., subprocess.CompletedProcess],
    *,
    native_macos: bool,
    sleeper: Callable[[float], None],
    max_attempts: int = 3,
    retry_delay: float = 0.5,
    monotonic: Callable[[], float] | None = None,
    deadline: float | None = None,
) -> tuple[set[int], set[int]]:
    attempts = max(1, max_attempts)
    for attempt in range(attempts):
        try:
            return wechat_processes(run_ps, native_macos=native_macos)
        except OSError:
            if attempt + 1 >= attempts:
                raise
            if deadline is not None and monotonic is not None:
                remaining = deadline - monotonic()
                if remaining <= 0:
                    raise _ProbeRetryDeadlineExceeded(
                        "process probe retry deadline exceeded"
                    )
                sleeper(min(retry_delay, remaining))
                if monotonic() >= deadline:
                    raise _ProbeRetryDeadlineExceeded(
                        "process probe retry deadline exceeded"
                    )
            else:
                sleeper(retry_delay)
    raise AssertionError("unreachable")


def macos_windows() -> list[dict]:
    cg = _macos_framework("CoreGraphics")
    cf = _macos_framework("CoreFoundation")
    ptr, index = ctypes.c_void_p, ctypes.c_long
    functions = (
        (cg.CGWindowListCopyWindowInfo, [ctypes.c_uint32, ctypes.c_uint32], ptr),
        (
            cg.CGRectMakeWithDictionaryRepresentation,
            [ptr, ctypes.POINTER(_CGRect)],
            ctypes.c_bool,
        ),
        (cf.CFArrayGetCount, [ptr], index),
        (cf.CFArrayGetValueAtIndex, [ptr, index], ptr),
        (cf.CFDictionaryGetValue, [ptr, ptr], ptr),
        (cf.CFNumberGetValue, [ptr, ctypes.c_int, ptr], ctypes.c_bool),
        (cf.CFBooleanGetValue, [ptr], ctypes.c_bool),
        (cf.CFStringGetCString, [ptr, ptr, index, ctypes.c_uint32], ctypes.c_bool),
        (cf.CFRelease, [ptr], None),
    )
    for fn, args, res in functions:
        fn.argtypes = args
        fn.restype = res

    int_keys = (
        ("layer", ptr.in_dll(cg, "kCGWindowLayer")),
        ("pid", ptr.in_dll(cg, "kCGWindowOwnerPID")),
        ("window_number", ptr.in_dll(cg, "kCGWindowNumber")),
    )
    str_keys = (
        ("name", ptr.in_dll(cg, "kCGWindowName")),
        ("owner", ptr.in_dll(cg, "kCGWindowOwnerName")),
    )
    onscreen_key = ptr.in_dll(cg, "kCGWindowIsOnscreen")
    bounds_key = ptr.in_dll(cg, "kCGWindowBounds")

    windows = cg.CGWindowListCopyWindowInfo(CG_WINDOW_LIST_OPTIONS, 0)
    if not windows:
        raise OSError("window list unavailable")
    result: list[dict] = []
    try:
        for i in range(cf.CFArrayGetCount(windows)):
            entry = cf.CFArrayGetValueAtIndex(windows, i)
            window: dict = {}
            for name, key in int_keys:
                val = cf.CFDictionaryGetValue(entry, key)
                if val:
                    num = ctypes.c_int64()
                    if cf.CFNumberGetValue(val, 4, ctypes.byref(num)):
                        window[name] = num.value
            for name, key in str_keys:
                val = cf.CFDictionaryGetValue(entry, key)
                if val:
                    buf = ctypes.create_string_buffer(1024)
                    if cf.CFStringGetCString(val, buf, len(buf), 0x08000100):
                        window[name] = buf.value.decode("utf-8")
            onscreen_val = cf.CFDictionaryGetValue(entry, onscreen_key)
            window["is_onscreen"] = (
                bool(cf.CFBooleanGetValue(onscreen_val)) if onscreen_val else False
            )
            bounds_val = cf.CFDictionaryGetValue(entry, bounds_key)
            if bounds_val:
                rect = _CGRect()
                if cg.CGRectMakeWithDictionaryRepresentation(
                    bounds_val, ctypes.byref(rect)
                ):
                    window["x"] = rect.x
                    window["y"] = rect.y
                    window["width"] = rect.width
                    window["height"] = rect.height
            result.append(window)
    finally:
        cf.CFRelease(windows)
    return result


def _window_size(window: dict) -> tuple[float, float]:
    bounds = window.get("bounds")
    src = bounds if isinstance(bounds, dict) else window
    width = src.get("width", src.get("Width", 0))
    height = src.get("height", src.get("Height", 0))
    try:
        return float(width), float(height)
    except (TypeError, ValueError):
        return 0.0, 0.0


def _is_official_wechat_window(window: dict, pids: set[int] | None) -> bool:
    if window.get("layer") != 0:
        return False
    if window.get("is_onscreen") is not True:
        return False
    if window.get("owner") not in WECHAT_NAMES:
        return False
    if pids is not None:
        pid = window.get("pid")
        if type(pid) is not int or pid not in pids:
            return False
    return True


def _is_main_window(window: dict, pids: set[int] | None) -> bool:
    if not _is_official_wechat_window(window, pids):
        return False
    if window.get("name") not in WECHAT_NAMES:
        return False
    width, height = _window_size(window)
    return width >= MIN_MAIN_WIDTH and height >= MIN_MAIN_HEIGHT


def _is_login_window(window: dict, pids: set[int] | None) -> bool:
    if not _is_official_wechat_window(window, pids):
        return False
    if window.get("name") not in WECHAT_NAMES:
        return False
    wid = window.get("window_number")
    if type(wid) is not int or wid <= 0:
        return False
    width, height = _window_size(window)
    if width < MIN_LOGIN_WIDTH or height < MIN_LOGIN_HEIGHT:
        return False
    return width < MIN_MAIN_WIDTH or height < MIN_MAIN_HEIGHT


def _positive_window_size(window: dict) -> tuple[float, float] | None:
    bounds = window.get("bounds")
    src = bounds if isinstance(bounds, dict) else window
    raw_w = src.get("width", src.get("Width"))
    raw_h = src.get("height", src.get("Height"))
    if (
        raw_w is None
        or raw_h is None
        or isinstance(raw_w, bool)
        or isinstance(raw_h, bool)
    ):
        return None
    try:
        width = float(raw_w)
        height = float(raw_h)
    except (TypeError, ValueError):
        return None
    if not (
        math.isfinite(width)
        and math.isfinite(height)
        and width > 0.0
        and height > 0.0
    ):
        return None
    return width, height


def _is_named_wechat_dialog(
    window: dict,
    pids: set[int] | None,
    *,
    allow_small_layer0: bool = False,
) -> bool:
    layer = window.get("layer")
    if type(layer) is not int or layer < 0:
        return False
    if window.get("is_onscreen") is not True:
        return False
    if window.get("owner") not in WECHAT_NAMES:
        return False
    if pids is not None:
        pid = window.get("pid")
        if type(pid) is not int or pid not in pids:
            return False
    name = window.get("name")
    if not (
        isinstance(name, str)
        and name.strip()
        and name not in WECHAT_NAMES
        and name != "趋势动物Pro"
    ):
        return False
    if allow_small_layer0 and layer == 0:
        return True
    size = _positive_window_size(window)
    if size is None:
        return layer == 0
    width, height = size
    return width >= 100 and height >= 80


def _is_explicit_security_dialog_title(name: str) -> bool:
    return _has_security_challenge([name])


def _classify_frontmost_wechat_window(
    windows: list[dict], pids: set[int] | None
) -> tuple[str, dict | None]:
    # Pass 1: explicit security challenge dialog anywhere on screen takes priority,
    # including small layer-0 windows with an explicit challenge title.
    for win in windows:
        if _is_named_wechat_dialog(
            win, pids, allow_small_layer0=True
        ) and _is_explicit_security_dialog_title(str(win.get("name", ""))):
            return "security_challenge", win
    # Pass 2: front-to-back z-order; unknown dialogs (>=100x80 on any layer,
    # ignoring tiny macOS overlay pills like 66x20 "Window") ahead block, while
    # behind are bypassed so remaining windows are still scanned for main.
    first_login: dict | None = None
    for win in windows:
        if _is_named_wechat_dialog(win, pids):
            if first_login is None:
                return "security_challenge", win
            continue
        if _is_main_window(win, pids):
            return "main", win
        if _is_login_window(win, pids) and first_login is None:
            first_login = win
    if first_login is not None:
        return "login", first_login
    return "none", None


def _validate_output_path(path: Path) -> Path:
    if ".." in path.parts:
        raise ValueError("path traversal '..' is forbidden in output path")
    if path.is_symlink():
        raise ValueError("symlink output path is forbidden")
    parent = path.parent
    if parent.is_symlink():
        raise ValueError("symlink parent directory is forbidden")
    if not parent.is_dir():
        raise ValueError("output parent directory does not exist")
    try:
        dir_fd = os.open(parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError as error:
        raise ValueError("output parent directory is invalid or symlink") from error
    os.close(dir_fd)
    try:
        info = path.lstat()
    except FileNotFoundError:
        return path
    if stat.S_ISLNK(info.st_mode):
        raise ValueError("symlink output path is forbidden")
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("output path must be a regular file")
    return path


def _default_capture_window(window_id: int, output_path: Path) -> None:
    subprocess.run(
        ["/usr/sbin/screencapture", "-x", "-o", "-l", str(window_id), str(output_path)],
        check=True,
        capture_output=True,
        timeout=10.0,
    )
    try:
        st = os.lstat(output_path)
    except FileNotFoundError as error:
        raise CaptureFrameUnavailable("screencapture produced no frame") from error
    if stat.S_ISLNK(st.st_mode):
        raise ValueError("capture target became a symlink")
    if not stat.S_ISREG(st.st_mode) or st.st_size == 0:
        raise CaptureFrameUnavailable("screencapture produced empty frame")


def _parse_vision_output(
    stdout: str | bytes | None,
) -> tuple[list[str], list[str]]:
    if isinstance(stdout, bytes):
        stdout = stdout.decode("utf-8", errors="replace")
    parsed = json.loads(stdout or "{}")
    if isinstance(parsed, dict):
        qr = [p for p in parsed.get("qr", []) if isinstance(p, str)]
        text = [t for t in parsed.get("text", []) if isinstance(t, str)]
        return qr, text
    if isinstance(parsed, list):
        return [p for p in parsed if isinstance(p, str)], []
    return [], []


def _default_analyze_image(
    image_path: Path, timeout: float = VISION_TIMEOUT_SECONDS
) -> tuple[list[str], list[str]]:
    proc = subprocess.run(
        ["/usr/bin/swift", "-", str(image_path)],
        input=VISION_QR_SWIFT,
        text=True,
        capture_output=True,
        check=True,
        timeout=timeout,
    )
    return _parse_vision_output(proc.stdout)


# Valid 64x64 white RGB PNG (macOS Vision rejects images <= 2px with Code=13).
_MINIMAL_WARMUP_PNG = (
    b"\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR"
    b"\x00\x00\x00@\x00\x00\x00@\x08\x02\x00\x00\x00%\x0b\xe6"
    b"\x89\x00\x00\x00KIDATx\xda\xed\xcf1\r\x00"
    b"\x00\x0c\x03\xa0\xfa7\xddJ\xd8\xbd\x04\x1c\x90>\x17\x01"
    b"\x01\x01\x01\x01\x01\x01\x01\x01\x01\x01\x01\x01\x01\x01\x01\x01"
    b"\x01\x01\x01\x01\x01\x01\x01\x01\x01\x01\x01\x01\x01\x01\x01\x01"
    b"\x01\x01\x01\x01\x01\x01\x01\x01\x01\x01\x01\x01\x01\x81\xcb\x00"
    b"\xcaS\xd2\xc2\x1c5\xb7\x04\x00\x00\x00\x00IEND"
    b"\xaeB`\x82"
)


class _VisionAnalyzer:
    """Precompile VISION_QR_SWIFT once per capture_qr invocation."""

    def __init__(
        self,
        compiler_runner: Callable[..., subprocess.CompletedProcess] | None = None,
        exec_runner: Callable[..., subprocess.CompletedProcess] | None = None,
        timeout: float = VISION_TIMEOUT_SECONDS,
    ) -> None:
        self._compiler_runner = compiler_runner or subprocess.run
        self._exec_runner = exec_runner or subprocess.run
        self._timeout = timeout
        self._temp_dir: Path | None = None
        self._binary: Path | None = None

    def __enter__(self) -> _VisionAnalyzer:
        temp_root = Path(tempfile.gettempdir()).resolve()
        temp_dir = Path(tempfile.mkdtemp(prefix="wechat-vision-", dir=temp_root))
        try:
            os.chmod(temp_dir, 0o700)
            self._temp_dir = temp_dir
            src_path = temp_dir / "vision_qr.swift"
            bin_path = temp_dir / "vision_qr"
            fd = os.open(src_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                os.write(fd, VISION_QR_SWIFT.encode("utf-8"))
            finally:
                os.close(fd)
            os.chmod(src_path, 0o600)
            try:
                self._compiler_runner(
                    ["/usr/bin/swiftc", "-O", "-o", str(bin_path), str(src_path)],
                    capture_output=True,
                    check=True,
                    timeout=self._timeout,
                )
            except (OSError, subprocess.SubprocessError):
                shutil.rmtree(temp_dir, ignore_errors=True)
                self._temp_dir = None
                self._binary = None
            else:
                self._binary = bin_path
        except BaseException:
            shutil.rmtree(temp_dir, ignore_errors=True)
            self._temp_dir = None
            self._binary = None
            raise
        return self

    def analyze(self, image_path: Path) -> tuple[list[str], list[str]]:
        if self._binary is None:
            return _default_analyze_image(image_path, timeout=self._timeout)
        proc = self._exec_runner(
            [str(self._binary), str(image_path)],
            text=True,
            capture_output=True,
            check=True,
            timeout=self._timeout,
        )
        return _parse_vision_output(proc.stdout)

    def warmup(self) -> None:
        if self._temp_dir is not None:
            warmup_path = self._temp_dir / "warmup.png"
            warmup_path.unlink(missing_ok=True)
            fd = os.open(warmup_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        else:
            fd, name = tempfile.mkstemp(
                prefix="wechat-vision-warmup-",
                suffix=".png",
                dir=Path(tempfile.gettempdir()).resolve(),
            )
            warmup_path = Path(name)
        try:
            try:
                os.fchmod(fd, 0o600)
                os.write(fd, _MINIMAL_WARMUP_PNG)
            finally:
                os.close(fd)
            os.chmod(warmup_path, 0o600)
            self.analyze(warmup_path)
        finally:
            warmup_path.unlink(missing_ok=True)

    def __exit__(self, exc_type, exc, tb) -> None:
        if self._temp_dir is not None:
            shutil.rmtree(self._temp_dir, ignore_errors=True)
            self._temp_dir = None
        self._binary = None


def _has_security_challenge(lines: list[str]) -> bool:
    folded = "\n".join(lines).casefold()
    return any(
        marker.casefold() in folded for marker in SECURITY_CHALLENGE_MARKERS
    ) or bool(re.search(r"\bsms\b", folded, re.IGNORECASE))


def _has_routine_login_text(lines: list[str]) -> bool:
    folded = "\n".join(lines).casefold()
    return any(marker.casefold() in folded for marker in ROUTINE_LOGIN_MARKERS)


def _is_routine_relogin_popup(lines: list[str]) -> bool:
    folded = "\n".join(lines).casefold()
    return ("为了你的账号安全" in folded or "请重新登录" in folded) and (
        "我知道了" in folded or bool(re.search(r"\bgot it\b", folded))
    )


def _has_switch_or_cancel_control_line(lines: list[str]) -> bool:
    return any(
        line.strip().casefold() in ("切换账号", "switch account", "取消", "cancel")
        for line in lines
    )


def _has_l1_control_line(lines: list[str]) -> bool:
    return any(
        line.strip().casefold()
        in (
            "进入微信",
            "log in",
            "login",
            "切换账号",
            "switch account",
            "取消",
            "cancel",
        )
        for line in lines
    )


def _is_quick_relogin_screen(lines: list[str]) -> bool:
    folded = "\n".join(lines).casefold()
    return (
        "进入微信" in folded
        and ("切换账号" in folded or "switch account" in folded)
        and "为了你的账号安全" not in folded
        and "请重新登录" not in folded
        and "扫码登录" not in folded
    )


def _default_quick_relogin_action(
    action: str, wid: int, pids: set[int],
) -> QuickReloginOutcome:
    if sys.platform != "darwin" or not pids:
        return False
    try:
        result = subprocess.run(
            ["/usr/bin/swift", "-", action, str(wid), *map(str, sorted(pids))],
            input=QUICK_RELOGIN_SWIFT,
            text=True,
            capture_output=True,
            check=False,
            timeout=10.0,
        )
    except (OSError, subprocess.SubprocessError):
        return False
    if result.returncode == 3:
        return "security_challenge"
    return result.returncode == 0


def _default_terminate_wechat_app(mode: str, pids: set[int]) -> None:
    if mode not in {"graceful", "force"}:
        raise ValueError(f"Unsupported terminate mode: {mode!r}")
    if not pids:
        return
    subprocess.run(
        ["/usr/bin/swift", "-", mode, *(str(pid) for pid in sorted(pids))],
        input=TERMINATE_WECHAT_SWIFT,
        text=True,
        capture_output=True,
        check=False,
        timeout=VISION_TIMEOUT_SECONDS,
    )


def _verify_official_wechat_pid(pid: int) -> bool:
    resolved = _macos_executable(pid)
    if resolved is None:
        raise ProcessLookupError(pid)
    return resolved == WECHAT_EXECUTABLE


def _filter_verified_pids(
    pids: set[int],
    verify_pid_fn: Callable[[int], bool] | None,
    kill_fn: Callable[[int, int], None],
) -> set[int]:
    if verify_pid_fn is None:
        return set(pids)
    verified: set[int] = set()
    for pid in sorted(pids):
        try:
            ok = verify_pid_fn(pid)
        except ProcessLookupError:
            continue
        if not ok:
            try:
                kill_fn(pid, 0)
            except ProcessLookupError:
                continue
            except PermissionError:
                pass
            raise OSError("WeChat process identity changed before restart")
        verified.add(pid)
    return verified


def _wait_pids_exit(
    pids: set[int],
    deadline: float,
    kill_fn: Callable[[int, int], None],
    monotonic: Callable[[], float],
    sleep: Callable[[float], None],
) -> set[int]:
    remaining = set(pids)
    while remaining:
        alive: set[int] = set()
        for pid in sorted(remaining):
            try:
                kill_fn(pid, 0)
                alive.add(pid)
            except ProcessLookupError:
                pass
            except PermissionError:
                alive.add(pid)
        remaining = alive
        if not remaining:
            break
        now = monotonic()
        if now >= deadline:
            break
        sleep(min(0.2, deadline - now))
    return remaining


def _default_restart_wechat(
    pids: set[int],
    *,
    monotonic: Callable[[], float],
    sleep: Callable[[float], None],
    grace: float = 3.0,
    term_grace: float = 2.0,
    force_grace: float = 2.0,
    terminate_runner: Callable[[str, set[int]], None] | None = None,
    kill_fn: Callable[[int, int], None] | None = None,
    open_runner: Callable[[], None] | None = None,
    verify_pid_fn: Callable[[int], bool] | None = None,
) -> None:
    kill = kill_fn or os.kill
    use_appkit = terminate_runner is not None or sys.platform == "darwin"
    terminate_app = terminate_runner or _default_terminate_wechat_app
    if (
        verify_pid_fn is None
        and sys.platform == "darwin"
        and kill_fn is None
        and terminate_runner is None
    ):
        verify_pid_fn = _verify_official_wechat_pid
    open_app = open_runner or (
        lambda: subprocess.run(
            ["/usr/bin/open", "-a", WECHAT_APP],
            check=True,
            capture_output=True,
            timeout=10.0,
        )
    )

    remaining = set(pids)
    if remaining and use_appkit:
        remaining = _filter_verified_pids(remaining, verify_pid_fn, kill)
        if remaining:
            try:
                terminate_app("graceful", remaining)
            except (OSError, subprocess.SubprocessError):
                pass
            remaining = _wait_pids_exit(
                remaining, monotonic() + max(0.0, grace), kill, monotonic, sleep
            )
    if remaining:
        remaining = _filter_verified_pids(remaining, verify_pid_fn, kill)
        if remaining:
            for pid in sorted(remaining):
                try:
                    kill(pid, signal.SIGTERM)
                except (ProcessLookupError, PermissionError):
                    pass
            remaining = _wait_pids_exit(
                remaining, monotonic() + max(0.0, term_grace), kill, monotonic, sleep
            )
    if remaining and use_appkit:
        remaining = _filter_verified_pids(remaining, verify_pid_fn, kill)
        if remaining:
            terminate_app("force", remaining)
            remaining = _wait_pids_exit(
                remaining, monotonic() + max(0.0, force_grace), kill, monotonic, sleep
            )
    if remaining:
        raise OSError("WeChat did not exit before restart")
    open_app()


def _qr_fingerprint(payload: str) -> str:
    return hashlib.sha256(payload.strip().encode("utf-8")).hexdigest()


def is_valid_qr_payload(payload: str) -> bool:
    text = payload.strip()
    if not text or "?" in text or "#" in text or "@" in text:
        return False
    try:
        parsed = urlsplit(text)
        port = parsed.port
    except ValueError:
        return False
    if (
        parsed.username is not None
        or parsed.password is not None
        or parsed.fragment
        or parsed.query
        or port is not None
        or ":" in parsed.netloc
    ):
        return False
    if parsed.hostname in DESKTOP_LOGIN_HOSTS:
        return parsed.scheme == "https" and bool(
            DESKTOP_LOGIN_PATH_RE.fullmatch(parsed.path)
        )
    if parsed.hostname == "weixin.qq.com":
        return parsed.scheme in {"http", "https"} and bool(
            WEIXIN_SHORT_PATH_RE.fullmatch(parsed.path)
        )
    return False


def _remove_promote_file(promote_path: Path, *, unwinding: bool = False) -> None:
    try:
        promote_path.unlink(missing_ok=True)
    except OSError as error:
        with contextlib.suppress(OSError):
            st = os.lstat(promote_path)
            if stat.S_ISREG(st.st_mode) and not stat.S_ISLNK(st.st_mode):
                os.chmod(promote_path, 0o600)
        raise _StageCleanupError(
            "stage_cleanup_failed", unwinding=unwinding
        ) from error


def _create_promote_file(parent: Path) -> Path:
    fd, name = tempfile.mkstemp(
        prefix="wechat-qr-promote-", suffix=".png", dir=parent
    )
    promote_path = Path(name)
    try:
        os.fchmod(fd, 0o600)
    except BaseException:
        os.close(fd)
        _remove_promote_file(promote_path, unwinding=True)
        raise
    os.close(fd)
    return promote_path


@contextlib.contextmanager
def _stage_capture_path(parent: Path) -> Iterator[Path]:
    """Create a private 0700 stage dir on parent's filesystem with a non-dot PNG."""
    stage_dir = Path(tempfile.mkdtemp(prefix="wechat-qr-stage-", dir=parent))
    stage_path = stage_dir / "frame.png"
    unwinding = False
    try:
        os.chmod(stage_dir, 0o700)
        yield stage_path
    except BaseException:
        unwinding = True
        raise
    finally:
        cleanup_error: OSError | None = None
        try:
            stage_path.unlink(missing_ok=True)
        except OSError as error:
            cleanup_error = error
            with contextlib.suppress(OSError):
                st = os.lstat(stage_path)
                if stat.S_ISREG(st.st_mode) and not stat.S_ISLNK(st.st_mode):
                    os.chmod(stage_path, 0o600)
            with contextlib.suppress(OSError):
                os.chmod(stage_dir, 0o700)
        if cleanup_error is not None:
            raise _StageCleanupError(
                "stage_cleanup_failed", unwinding=unwinding
            ) from cleanup_error
        try:
            shutil.rmtree(stage_dir)
        except FileNotFoundError:
            pass
        except OSError as error:
            with contextlib.suppress(OSError):
                os.chmod(stage_dir, 0o700)
            raise _StageCleanupError(
                "stage_cleanup_failed", unwinding=unwinding
            ) from error


def _non_login_window_result(
    kind: str,
    classified_win: dict | None,
    restarts: int,
    target_path: Path,
    owns_output: bool,
) -> CaptureResult | None:
    if kind == "security_challenge":
        if owns_output:
            target_path.unlink(missing_ok=True)
        return CaptureResult(
            status="security_challenge",
            window_id=(
                classified_win.get("window_number") if classified_win else None
            ),
            restarts=restarts,
            reason="verification_dialog_ahead_of_login",
        )
    if kind == "main":
        if owns_output:
            target_path.unlink(missing_ok=True)
        return CaptureResult(
            status="already_logged_in",
            window_id=(
                classified_win.get("window_number") if classified_win else None
            ),
            restarts=restarts,
        )
    return None


def capture_qr(
    *,
    output_path: Path | str | None = None,
    max_restarts: int = 2,
    refresh: bool = False,
    login_window_timeout: float = 15.0,
    poll_interval: float = 0.5,
    ps_runner: Callable[..., subprocess.CompletedProcess] | None = None,
    screen_capture_preflight: Callable[[], bool] | None = None,
    window_list_provider: Callable[[], list[dict]] | None = None,
    capture_runner: Callable[[int, Path], None] | None = None,
    qr_decoder: Callable[[Path], list[str]] | None = None,
    screen_text_reader: Callable[[Path], list[str]] | None = None,
    restart_runner: Callable[[set[int]], None] | None = None,
    quick_relogin_runner: (
        Callable[[str, int, set[int]], QuickReloginOutcome] | None
    ) = None,
    quick_relogin_timeout: float = 6.0,
    monotonic: Callable[[], float] | None = None,
    sleep: Callable[[float], None] | None = None,
) -> CaptureResult:
    """Capture a WeChat login QR window and validate it locally with Vision."""
    if max_restarts < 0:
        raise ValueError("max_restarts must be non-negative")
    if refresh and max_restarts < 1:
        raise ValueError("refresh requires max_restarts >= 1")

    clock = monotonic or time.monotonic
    sleeper = sleep or time.sleep
    owns_output = output_path is None
    if output_path is None:
        fd, name = tempfile.mkstemp(
            prefix="wechat-login-qr-",
            suffix=".png",
            dir=Path(tempfile.gettempdir()).resolve(),
        )
        os.fchmod(fd, 0o600)
        os.close(fd)
        target_path = Path(name)
        target_path.unlink(missing_ok=True)
    else:
        target_path = _validate_output_path(Path(output_path))

    preflight = screen_capture_preflight or preflight_screen_capture
    if not preflight():
        return CaptureResult(
            status="probe_unavailable",
            reason="screen_capture_permission_unavailable",
        )

    get_windows = window_list_provider or macos_windows
    classify_windows = _classify_frontmost_wechat_window
    capture = capture_runner or _default_capture_window
    quick_relogin = quick_relogin_runner or _default_quick_relogin_action
    restarter = restart_runner or (
        lambda pids: _default_restart_wechat(pids, monotonic=clock, sleep=sleeper)
    )
    use_native_ps = ps_runner is None and sys.platform == "darwin"
    run_ps = ps_runner or subprocess.run

    with contextlib.ExitStack() as stack:
        vision_analyzer: _VisionAnalyzer | None = None
        vision_warmed_up = False
        warmup_compensated = False
        refresh_pending = refresh
        stale_fingerprints: set[str] = set()
        restart_limit = 1 if refresh else max_restarts
        final_non_ready_reason = "qr_decode_failed"
        enter_attempted = False

        def analyze_frame(image_path: Path) -> tuple[list[str], list[str]]:
            analyze = (
                vision_analyzer.analyze
                if vision_analyzer is not None
                else _default_analyze_image
            )
            if qr_decoder is None and screen_text_reader is None:
                return analyze(image_path)
            if qr_decoder is None:
                qr_list, _ = analyze(image_path)
            else:
                qr_list = qr_decoder(image_path)
            if screen_text_reader is None:
                text_list: list[str] = []
            else:
                text_list = screen_text_reader(image_path)
            return qr_list, text_list

        for restarts in range(restart_limit + 1):
            switch_attempted = False
            switch_confirmed = False
            try:
                roots, family = _probe_wechat_processes(
                    run_ps, native_macos=use_native_ps, sleeper=sleeper
                )
            except Exception:
                if owns_output:
                    target_path.unlink(missing_ok=True)
                return CaptureResult(
                    status="probe_unavailable",
                    restarts=restarts,
                    reason="process_probe_failed",
                )

            if restarts == 0 and not family:
                refresh_pending = False

            if not family and ps_runner is None:
                subprocess.run(
                    ["/usr/bin/open", "-a", WECHAT_APP],
                    check=True,
                    capture_output=True,
                    timeout=10.0,
                )

            deadline = clock() + max(0.0, login_window_timeout)
            current_routine_login = False
            last_login_wid: int | None = None
            last_non_ready_status = "qr_not_ready"
            last_non_ready_reason = "login_window_not_found"
            quick_relogin_deadline: float | None = None
            while True:
                current_routine_login = False
                switched_to_qr_page = False
                if not family:
                    try:
                        roots, family = wechat_processes(
                            run_ps, native_macos=use_native_ps
                        )
                    except Exception:
                        family = set()
                if family:
                    try:
                        windows = get_windows()
                    except Exception:
                        if owns_output:
                            target_path.unlink(missing_ok=True)
                        return CaptureResult(
                            status="probe_unavailable",
                            restarts=restarts,
                            reason="window_probe_failed",
                        )
                    kind, classified_win = classify_windows(
                        windows, family
                    )
                    early_result = _non_login_window_result(
                        kind, classified_win, restarts, target_path, owns_output
                    )
                    if early_result is not None:
                        return early_result
                    if kind == "none" or classified_win is None:
                        last_login_wid = None
                        last_non_ready_status = "qr_not_ready"
                        last_non_ready_reason = "login_window_not_found"
                    else:
                        run_capture = True
                        if (
                            qr_decoder is None
                            and sys.platform == "darwin"
                            and not vision_warmed_up
                        ):
                            t0 = clock()
                            warmup_ok = False
                            try:
                                if vision_analyzer is None:
                                    vision_analyzer = stack.enter_context(
                                        _VisionAnalyzer()
                                    )
                                vision_analyzer.warmup()
                                warmup_ok = True
                            except (
                                OSError,
                                subprocess.SubprocessError,
                                json.JSONDecodeError,
                            ):
                                current_routine_login = False
                                last_login_wid = None
                                last_non_ready_status = "unknown_login_state"
                                last_non_ready_reason = "vision_analysis_failed"
                            finally:
                                if not warmup_compensated:
                                    deadline += max(0.0, clock() - t0)
                                    warmup_compensated = True
                            if warmup_ok:
                                vision_warmed_up = True
                                continue
                            run_capture = False
                        if run_capture:
                            wid = int(classified_win["window_number"])
                            promote_path: Path | None = None
                            ready_qr_host: str | None = None
                            fast_restart = False
                            next_login_action = None
                            try:
                                try:
                                    with _stage_capture_path(
                                        target_path.parent
                                    ) as stage_path:
                                        frame_available = True
                                        try:
                                            capture(wid, stage_path)
                                        except (
                                            CaptureFrameUnavailable,
                                            subprocess.SubprocessError,
                                            OSError,
                                        ):
                                            frame_available = False
                                        if frame_available:
                                            try:
                                                stage_stat = os.lstat(stage_path)
                                            except FileNotFoundError:
                                                frame_available = False
                                            else:
                                                if stat.S_ISLNK(stage_stat.st_mode):
                                                    raise ValueError(
                                                        "capture target became "
                                                        "a symlink"
                                                    )
                                                if not stat.S_ISREG(
                                                    stage_stat.st_mode
                                                ):
                                                    raise ValueError(
                                                        "capture target is not "
                                                        "a regular file"
                                                    )
                                        if not frame_available:
                                            current_routine_login = False
                                            last_login_wid = None
                                            last_non_ready_status = "qr_not_ready"
                                            last_non_ready_reason = (
                                                "capture_frame_unavailable"
                                            )
                                        else:
                                            os.chmod(stage_path, 0o600)
                                            analyze_t0 = clock()
                                            try:
                                                payloads, ocr_lines = analyze_frame(
                                                    stage_path
                                                )
                                            except (
                                                subprocess.SubprocessError,
                                                OSError,
                                                json.JSONDecodeError,
                                            ):
                                                current_routine_login = False
                                                last_login_wid = None
                                                last_non_ready_status = (
                                                    "unknown_login_state"
                                                )
                                                last_non_ready_reason = (
                                                    "vision_analysis_failed"
                                                )
                                            else:
                                                analyze_dt = clock() - analyze_t0
                                                if _has_security_challenge(ocr_lines):
                                                    if owns_output:
                                                        target_path.unlink(
                                                            missing_ok=True
                                                        )
                                                    return CaptureResult(
                                                        status="security_challenge",
                                                        window_id=wid,
                                                        restarts=restarts,
                                                        reason=(
                                                            "security_challenge_"
                                                            "detected"
                                                        ),
                                                    )
                                                stale_frame = False
                                                is_fallback = (
                                                    vision_analyzer is not None
                                                    and getattr(
                                                        vision_analyzer,
                                                        "_binary",
                                                        object(),
                                                    )
                                                    is None
                                                )
                                                if is_fallback or analyze_dt >= 1.0:
                                                    try:
                                                        fresh_windows = get_windows()
                                                    except Exception:
                                                        if owns_output:
                                                            target_path.unlink(
                                                                missing_ok=True
                                                            )
                                                        return CaptureResult(
                                                            status="probe_unavailable",
                                                            restarts=restarts,
                                                            reason=(
                                                                "window_probe_failed"
                                                            ),
                                                        )
                                                    fresh_kind, fresh_win = (
                                                        classify_windows(
                                                            fresh_windows, family
                                                        )
                                                    )
                                                    fresh_early = (
                                                        _non_login_window_result(
                                                            fresh_kind,
                                                            fresh_win,
                                                            restarts,
                                                            target_path,
                                                            owns_output,
                                                        )
                                                    )
                                                    if fresh_early is not None:
                                                        return fresh_early
                                                    if (
                                                        fresh_kind != "login"
                                                        or fresh_win is None
                                                        or int(
                                                            fresh_win["window_number"]
                                                        )
                                                        != wid
                                                    ):
                                                        stale_frame = True
                                                        current_routine_login = False
                                                        last_login_wid = None
                                                        last_non_ready_status = (
                                                            "qr_not_ready"
                                                        )
                                                        last_non_ready_reason = (
                                                            "window_changed_during_"
                                                            "analysis"
                                                        )
                                                if (
                                                    not stale_frame
                                                    and analyze_dt
                                                    > MAX_FRAME_ANALYSIS_AGE
                                                ):
                                                    stale_frame = True
                                                    current_routine_login = False
                                                    last_login_wid = None
                                                    last_non_ready_status = (
                                                        "qr_not_ready"
                                                    )
                                                    last_non_ready_reason = (
                                                        "analysis_frame_stale"
                                                    )
                                                if not stale_frame:
                                                    valid = [
                                                        p.strip()
                                                        for p in payloads
                                                        if is_valid_qr_payload(p)
                                                    ]
                                                    is_quick_relogin = (
                                                        _is_quick_relogin_screen(
                                                            ocr_lines
                                                        )
                                                    )
                                                    is_relogin_popup = (
                                                        _is_routine_relogin_popup(
                                                            ocr_lines
                                                        )
                                                    )
                                                    has_switch_or_cancel = (
                                                        _has_switch_or_cancel_control_line(
                                                            ocr_lines
                                                        )
                                                    )
                                                    has_l1_control_line = (
                                                        _has_l1_control_line(ocr_lines)
                                                    )
                                                    switched_to_qr_page = (
                                                        switch_confirmed
                                                        and not is_quick_relogin
                                                        and not has_l1_control_line
                                                        and not is_relogin_popup
                                                        and any(
                                                            line.strip()
                                                            in (
                                                                "扫码登录",
                                                                "仅传输文件",
                                                            )
                                                            for line in ocr_lines
                                                        )
                                                    )
                                                    has_stale_qr = any(
                                                        _qr_fingerprint(p)
                                                        in stale_fingerprints
                                                        for p in valid
                                                    )
                                                    if (
                                                        valid
                                                        and not is_quick_relogin
                                                        and not has_stale_qr
                                                        and (
                                                            quick_relogin_deadline
                                                            is not None
                                                            or switch_attempted
                                                        )
                                                    ):
                                                        refresh_pending = False
                                                    if valid and is_quick_relogin:
                                                        if refresh_pending:
                                                            stale_fingerprints.update(
                                                                _qr_fingerprint(p)
                                                                for p in valid
                                                            )
                                                        current_routine_login = False
                                                        last_login_wid = None
                                                        last_non_ready_status = (
                                                            "unknown_login_state"
                                                        )
                                                        last_non_ready_reason = (
                                                            "conflicting_quick_"
                                                            "relogin_and_qr"
                                                        )
                                                    elif refresh_pending and valid:
                                                        stale_fingerprints.update(
                                                            _qr_fingerprint(p)
                                                            for p in valid
                                                        )
                                                        current_routine_login = True
                                                        last_login_wid = wid
                                                        last_non_ready_status = (
                                                            "qr_not_ready"
                                                        )
                                                        last_non_ready_reason = (
                                                            "qr_refresh_required"
                                                        )
                                                        refresh_pending = False
                                                        fast_restart = True
                                                    elif (
                                                        not refresh_pending
                                                        and valid
                                                        and not has_stale_qr
                                                    ):
                                                        os.chmod(stage_path, 0o600)
                                                        promote_path = (
                                                            _create_promote_file(
                                                                target_path.parent
                                                            )
                                                        )
                                                        os.replace(
                                                            stage_path, promote_path
                                                        )
                                                        ready_qr_host = urlsplit(
                                                            valid[0]
                                                        ).hostname
                                                    elif valid:
                                                        current_routine_login = True
                                                        last_login_wid = wid
                                                        last_non_ready_status = (
                                                            "qr_not_ready"
                                                        )
                                                        last_non_ready_reason = (
                                                            "qr_unchanged_after_"
                                                            "refresh"
                                                        )
                                                    elif not is_relogin_popup and (
                                                        is_quick_relogin
                                                        or (
                                                            quick_relogin_deadline
                                                            is not None
                                                            and has_switch_or_cancel
                                                        )
                                                        or (
                                                            switch_attempted
                                                            and has_l1_control_line
                                                        )
                                                    ):
                                                        last_login_wid = wid
                                                        last_non_ready_status = (
                                                            "qr_not_ready"
                                                        )
                                                        last_non_ready_reason = (
                                                            "quick_relogin_incomplete"
                                                        )
                                                        if (
                                                            not enter_attempted
                                                            and quick_relogin_deadline
                                                            is None
                                                            and not switch_attempted
                                                        ):
                                                            next_login_action = (
                                                                "enter_wechat"
                                                            )
                                                        elif not switch_attempted and (
                                                            quick_relogin_deadline
                                                            is None
                                                            or clock()
                                                            >= quick_relogin_deadline
                                                        ):
                                                            next_login_action = (
                                                                "switch_to_qr"
                                                            )
                                                    elif _has_routine_login_text(
                                                        ocr_lines
                                                    ):
                                                        if switched_to_qr_page:
                                                            refresh_pending = False
                                                        if refresh_pending:
                                                            current_routine_login = (
                                                                False
                                                            )
                                                            last_login_wid = None
                                                            last_non_ready_status = (
                                                                "qr_not_ready"
                                                            )
                                                            last_non_ready_reason = (
                                                                "refresh_baseline_"
                                                                "qr_not_found"
                                                            )
                                                        elif (
                                                            not refresh
                                                            and is_relogin_popup
                                                        ):
                                                            current_routine_login = (
                                                                True
                                                            )
                                                            last_login_wid = wid
                                                            last_non_ready_status = (
                                                                "qr_not_ready"
                                                            )
                                                            last_non_ready_reason = (
                                                                "routine_relogin_"
                                                                "popup_detected"
                                                            )
                                                            if restarts < restart_limit:
                                                                fast_restart = True
                                                        else:
                                                            current_routine_login = (
                                                                True
                                                            )
                                                            last_login_wid = wid
                                                            last_non_ready_status = (
                                                                "qr_not_ready"
                                                            )
                                                            last_non_ready_reason = (
                                                                "qr_decode_failed"
                                                            )
                                                    else:
                                                        current_routine_login = False
                                                        last_login_wid = None
                                                        last_non_ready_status = (
                                                            "unknown_login_state"
                                                        )
                                                        last_non_ready_reason = (
                                                            "unrecognized_login_"
                                                            "screen"
                                                        )
                                except _StageCleanupError as cleanup_err:
                                    if promote_path is not None:
                                        try:
                                            _remove_promote_file(
                                                promote_path,
                                                unwinding=cleanup_err.unwinding,
                                            )
                                        except _StageCleanupError:
                                            pass
                                        promote_path = None
                                    if owns_output:
                                        with contextlib.suppress(OSError):
                                            target_path.unlink(missing_ok=True)
                                    if cleanup_err.unwinding:
                                        raise
                                    return CaptureResult(
                                        status="cleanup_failed",
                                        window_id=wid,
                                        restarts=restarts,
                                        reason="stage_cleanup_failed",
                                    )
                                if (
                                    ready_qr_host is not None
                                    and promote_path is not None
                                ):
                                    try:
                                        os.replace(promote_path, target_path)
                                        promote_path = None
                                    except OSError:
                                        try:
                                            _remove_promote_file(
                                                promote_path, unwinding=False
                                            )
                                        except _StageCleanupError:
                                            promote_path = None
                                            return CaptureResult(
                                                status="cleanup_failed",
                                                window_id=wid,
                                                restarts=restarts,
                                                reason="stage_cleanup_failed",
                                            )
                                        promote_path = None
                                        raise
                                    return CaptureResult(
                                        status="qr_ready",
                                        output_path=str(target_path),
                                        window_id=wid,
                                        qr_verified=True,
                                        qr_host=ready_qr_host,
                                        restarts=restarts,
                                    )
                            finally:
                                if promote_path is not None:
                                    _remove_promote_file(
                                        promote_path, unwinding=True
                                    )
                            if next_login_action is not None:
                                acted = quick_relogin(
                                    next_login_action, wid, roots or family
                                )
                                if acted == "security_challenge":
                                    if owns_output:
                                        target_path.unlink(missing_ok=True)
                                    return CaptureResult(
                                        status="security_challenge",
                                        window_id=wid,
                                        restarts=restarts,
                                        reason="security_challenge_detected",
                                    )
                                if next_login_action == "enter_wechat":
                                    enter_attempted = True
                                    wait = (
                                        max(0.0, quick_relogin_timeout) if acted else 0
                                    )
                                    quick_relogin_deadline = min(
                                        deadline, clock() + wait,
                                    )
                                    continue
                                switch_attempted = True
                                switch_confirmed = acted is True
                                # Read back the screen even after an unknown outcome.
                                continue
                            if fast_restart:
                                break
                now = clock()
                if now >= deadline:
                    break
                next_check = deadline
                if quick_relogin_deadline is not None and now < quick_relogin_deadline:
                    next_check = quick_relogin_deadline
                step = min(max(0.05, poll_interval), next_check - now)
                sleeper(step)

            if (
                (switch_attempted and not switched_to_qr_page)
                or not (current_routine_login and last_login_wid is not None)
            ):
                if owns_output:
                    target_path.unlink(missing_ok=True)
                if (
                    switch_attempted
                    and last_non_ready_reason == "refresh_baseline_qr_not_found"
                ):
                    last_non_ready_reason = "quick_relogin_incomplete"
                return CaptureResult(
                    status=last_non_ready_status,
                    restarts=restarts,
                    reason=last_non_ready_reason,
                )

            final_non_ready_reason = last_non_ready_reason
            if restarts < restart_limit:
                try:
                    restarter(roots or family)
                except (OSError, subprocess.SubprocessError):
                    if owns_output:
                        target_path.unlink(missing_ok=True)
                    return CaptureResult(
                        status="restart_failed",
                        restarts=restarts,
                        reason="wechat_restart_failed",
                    )

    if owns_output:
        target_path.unlink(missing_ok=True)
    return CaptureResult(
        status="qr_not_ready",
        restarts=restart_limit,
        reason=final_non_ready_reason,
    )


def wait_for_login(
    *,
    timeout: float = 120.0,
    poll_interval: float = 1.0,
    ps_runner: Callable[..., subprocess.CompletedProcess] | None = None,
    screen_capture_preflight: Callable[[], bool] | None = None,
    window_list_provider: Callable[[], list[dict]] | None = None,
    monotonic: Callable[[], float] | None = None,
    sleep: Callable[[float], None] | None = None,
) -> LoginWaitResult:
    """Poll CoreGraphics windows until an on-screen WeChat main window appears."""
    clock = monotonic or time.monotonic
    sleeper = sleep or time.sleep
    start = clock()
    deadline = start + max(0.0, timeout)

    if screen_capture_preflight is not None or window_list_provider is None:
        preflight = screen_capture_preflight or preflight_screen_capture
        if not preflight():
            return LoginWaitResult(
                status="probe_unavailable",
                elapsed=max(0.0, clock() - start),
                reason="screen_capture_permission_unavailable",
            )

    get_windows = window_list_provider or macos_windows
    use_ps = ps_runner is not None or window_list_provider is None
    use_native_ps = ps_runner is None and sys.platform == "darwin"
    run_ps = ps_runner or subprocess.run

    while True:
        pids: set[int] | None = None
        if use_ps:
            try:
                _, pids = _probe_wechat_processes(
                    run_ps,
                    native_macos=use_native_ps,
                    sleeper=sleeper,
                    monotonic=clock,
                    deadline=deadline,
                )
            except _ProbeRetryDeadlineExceeded:
                return LoginWaitResult(
                    status="timeout",
                    elapsed=max(0.0, clock() - start),
                    reason="login_timeout",
                )
            except Exception:
                return LoginWaitResult(
                    status="probe_unavailable",
                    elapsed=max(0.0, clock() - start),
                    reason="process_probe_failed",
                )
        if pids is None or pids:
            try:
                windows = get_windows()
            except Exception:
                return LoginWaitResult(
                    status="probe_unavailable",
                    elapsed=max(0.0, clock() - start),
                    reason="window_probe_failed",
                )
            kind, classified_win = _classify_frontmost_wechat_window(windows, pids)
            if kind == "security_challenge":
                return LoginWaitResult(
                    status="security_challenge",
                    window_id=(
                        classified_win.get("window_number")
                        if classified_win
                        else None
                    ),
                    elapsed=max(0.0, clock() - start),
                    reason="verification_dialog_detected",
                )
            if kind == "main" and classified_win is not None:
                now = clock()
                if now > deadline:
                    return LoginWaitResult(
                        status="timeout",
                        elapsed=max(0.0, now - start),
                        reason="login_timeout",
                    )
                width, height = _window_size(classified_win)
                return LoginWaitResult(
                    status="logged_in",
                    window_id=classified_win.get("window_number"),
                    width=width,
                    height=height,
                    elapsed=max(0.0, now - start),
                )
        now = clock()
        if now >= deadline:
            return LoginWaitResult(
                status="timeout",
                elapsed=max(0.0, now - start),
                reason="login_timeout",
            )
        step = min(max(0.05, poll_interval), deadline - now)
        if step <= 0:
            return LoginWaitResult(
                status="timeout",
                elapsed=max(0.0, now - start),
                reason="login_timeout",
            )
        sleeper(step)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    cap = subparsers.add_parser("capture", help="Capture and verify WeChat login QR.")
    cap.add_argument("--output", type=Path, default=None)
    cap.add_argument("--max-restarts", type=int, default=2)
    cap.add_argument(
        "--refresh",
        action="store_true",
        help="Force one graceful restart on a live login QR screen before capturing.",
    )
    cap.add_argument("--timeout", type=float, default=15.0)
    cap.add_argument("--poll-interval", type=float, default=0.5)
    wait = subparsers.add_parser(
        "wait-login", help="Poll until the WeChat main window appears."
    )
    wait.add_argument("--timeout", type=float, default=120.0)
    wait.add_argument("--poll-interval", type=float, default=1.0)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.command == "capture":
        try:
            result = capture_qr(
                output_path=args.output,
                max_restarts=args.max_restarts,
                refresh=args.refresh,
                login_window_timeout=args.timeout,
                poll_interval=args.poll_interval,
            )
        except ValueError as error:
            print(json.dumps({"status": "invalid_input", "reason": str(error)}))
            return 1
        except _StageCleanupError:
            print(
                json.dumps(
                    {"status": "cleanup_failed", "reason": "stage_cleanup_failed"}
                )
            )
            return 1
        print(json.dumps(asdict(result), ensure_ascii=False))
        return 0 if result.status in {"qr_ready", "already_logged_in"} else 1
    if args.command == "wait-login":
        result = wait_for_login(
            timeout=args.timeout,
            poll_interval=args.poll_interval,
        )
        print(json.dumps(asdict(result), ensure_ascii=False))
        if result.status == "logged_in":
            return 0
        return 2 if result.status == "timeout" else 1
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
