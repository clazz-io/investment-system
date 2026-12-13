import XCTest

// Runs only against the bundled synthetic dataset and an isolated app-support folder.
final class ReviewFlow: XCTestCase {
    @MainActor func testJourney() throws {
        let app = XCUIApplication()
        continueAfterFailure = false
        app.launchArguments = ["-cockpitUITest", "-journeyUITest", "-AppleLanguages", "(zh-Hans)", "-AppleLocale", "zh_CN"]
        app.launch()
        let demo = app.buttons["journey.demo"].firstMatch
        XCTAssertTrue(demo.waitForExistence(timeout: 10))
        demo.tap()
        let net = app.buttons["ledger.net"].firstMatch
        XCTAssertTrue(net.waitForExistence(timeout: 12))
        XCTAssertTrue(net.label.contains("104,061.76"))
        XCTAssertTrue(app.buttons["overview.distribution"].waitForExistence(timeout: 8))
        let image = XCTAttachment(screenshot: app.screenshot())
        image.name = "Journey-Overview"
        image.lifetime = .keepAlways
        add(image)
        app.buttons["amounts"].tap()
        XCTAssertFalse(net.label.contains("104,061.76"))
        app.terminate()
    }

    @MainActor func testLedger() throws {
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchArguments = [
            "-cockpitUITest", "-ledgerUITest", "-AppleLanguages", "(zh-Hans)", "-AppleLocale", "zh_CN",
        ]
        app.launch()
        func button(_ id: String) -> XCUIElement { app.buttons[id].firstMatch }
        func contains(_ text: String) -> XCUIElement {
            app.descendants(matching: .any).matching(
                NSPredicate(format: "label CONTAINS %@", text)
            ).firstMatch
        }
        func capture(_ name: String) {
            let image = XCTAttachment(screenshot: app.screenshot())
            image.name = name
            image.lifetime = .keepAlways
            add(image)
        }
        XCTAssertTrue(button("ledger.demo").waitForExistence(timeout: 8))
        capture("Ledger-Welcome")
        button("ledger.demo").tap()
        XCTAssertTrue(button("ledger.net").waitForExistence(timeout: 8))
        XCTAssertTrue(button("ledger.net").label.contains("16,860"))
        capture("Ledger-Overview")
        button("amounts").tap()
        XCTAssertFalse(contains("16,860").exists)
        XCTAssertTrue(button("ledger.net").label.contains("••••"))
        button("amounts").tap()
        app.buttons["tab.财务"].tap()
        XCTAssertTrue(button("ledger.credit").waitForExistence(timeout: 6))
        if !button("ledger.credit").isHittable { app.swipeUp() }
        XCTAssertTrue(button("ledger.credit").label.contains("800"))
        capture("Ledger-Spending")
        button("ledger.credit").tap()
        XCTAssertTrue(contains("信用卡退款").waitForExistence(timeout: 6))
        XCTAssertTrue(contains("−¥200").exists)
        XCTAssertFalse(contains("还款").exists)
        capture("Ledger-Evidence")
        button("entry.2026-01-04").tap()
        XCTAssertTrue(contains("synthetic/card-refund").waitForExistence(timeout: 6))
        XCTAssertTrue(contains("借贷平衡").exists)
        capture("Ledger-Event")
        app.navigationBars.buttons.firstMatch.tap()
        app.navigationBars.buttons.firstMatch.tap()
        button("账户").tap()
        XCTAssertTrue(contains("银行存款").waitForExistence(timeout: 5))
        XCTAssertTrue(contains("13,640").exists)
        button("流水").tap()
        XCTAssertTrue(contains("钱包采买").waitForExistence(timeout: 5))
        capture("Ledger-Journal")
        button("本期消费").tap()
        XCTAssertTrue(contains("信用卡退款").waitForExistence(timeout: 5))
        XCTAssertFalse(contains("信用卡还款").exists)
        button("现金变动").tap()
        XCTAssertTrue(contains("信用卡还款").waitForExistence(timeout: 5))
        XCTAssertFalse(contains("信用卡退款").exists)
    }

    @MainActor func testReadAndResume() throws {
        continueAfterFailure = false
        let app = XCUIApplication()
        func open(_ options: [String] = []) {
            app.launchArguments =
                ["-cockpitUITest", "-AppleLanguages", "(zh-Hans)", "-AppleLocale", "zh_CN"] + options
            app.launch()
        }
        func element(_ name: String) -> XCUIElement {
            app.descendants(matching: .any).matching(
                NSPredicate(format: "identifier == %@ OR label == %@", name, name)
            ).firstMatch
        }
        func touch(_ name: String, file: StaticString = #filePath, line: UInt = #line) {
            let button = element(name)
            for _ in 0..<4 {
                if button.waitForExistence(timeout: 2) && button.isHittable { break }
                app.swipeUp()
            }
            XCTAssertTrue(button.isHittable, name, file: file, line: line)
            button.tap()
        }
        func capture(_ name: String) {
            let image = XCTAttachment(screenshot: app.screenshot())
            image.name = name
            image.lifetime = .keepAlways
            add(image)
        }
        open()
        // Repeating the test in an existing simulator can find a previous synthetic archive.
        if !element("demo").waitForExistence(timeout: 3) {
            touch("today.account")
            touch("查看示例")
        } else {
            capture("01-Welcome")
            touch("demo")
        }
        XCTAssertTrue(element("today.change").waitForExistence(timeout: 8))
        XCTAssertTrue(element("to.assets").label.contains("24,250"))
        capture("02-Overview")
        touch("amounts")
        XCTAssertFalse(app.staticTexts["¥24,250"].exists)
        XCTAssertFalse(element("to.assets").label.contains("24,250"))
        XCTAssertTrue(element("to.assets").label.contains("••••"))
        XCTAssertFalse(element("to.reserve").label.contains("950"))
        touch("amounts")
        touch("to.assets")
        XCTAssertTrue(element("assets.positions").waitForExistence(timeout: 5))
        capture("02-BalanceSheet")
        app.navigationBars.buttons.firstMatch.tap()
        touch("to.spending")
        touch("to.cash")
        XCTAssertTrue(element("结余去了哪里？").waitForExistence(timeout: 5))
        for amount in ["2,700", "3,700", "1,500"] {
            XCTAssertTrue(
                app.descendants(matching: .any).matching(
                    NSPredicate(format: "label CONTAINS %@", amount)
                ).firstMatch.waitForExistence(timeout: 4))
        }
        capture("02-CashChanges")
        app.buttons["tab.总览"].tap()
        touch("to.reserve")
        XCTAssertTrue(element("预留的付款").waitForExistence(timeout: 5))
        capture("02-Reserve")
        app.navigationBars.buttons.firstMatch.tap()
        touch("today.change")
        XCTAssertTrue(element("估值").waitForExistence(timeout: 5))
        capture("03-Judgment")
        touch("估值")
        capture("04-A")
        touch("H 股 · 00001.HK")
        XCTAssertTrue(
            app.descendants(matching: .any).matching(NSPredicate(format: "label CONTAINS %@", "10 倍"))
                .firstMatch.waitForExistence(timeout: 4))
        capture("05-H")
        let history = app.buttons["valuation.old"].firstMatch
        XCTAssertTrue(history.waitForExistence(timeout: 5))
        XCTAssertTrue(history.isHittable, "Open the historical snapshot without scrolling past the scenarios")
        history.tap()
        XCTAssertTrue(element("history.close").waitForExistence(timeout: 8))
        XCTAssertTrue(element("history.base.price").waitForExistence(timeout: 5))
        XCTAssertEqual(element("history.base.price").value as? String, "11 HKD")
        XCTAssertEqual(element("history.base.margin").value as? String, "0%")
        app.swipeUp()
        XCTAssertTrue(element("history.bull.margin").waitForExistence(timeout: 5))
        capture("06-Historical")
        touch("history.close")
        XCTAssertTrue(element("valuation.old").waitForExistence(timeout: 5))
        touch("依据")
        capture("07-Sources")
        touch("compose")
        let question = element("question")
        XCTAssertTrue(question.waitForExistence(timeout: 6))
        question.tap()
        question.typeText("Check volume")
        capture("08-Note")
        touch("保存")
        XCTAssertTrue(element("compose").waitForExistence(timeout: 6))
        app.navigationBars.buttons.firstMatch.tap()
        app.buttons["tab.投资"].tap()
        touch("复核")
        touch("copy")
        XCTAssertTrue(element("copied").waitForExistence(timeout: 4))
        capture("09-Handoff")
        touch("我的便签")
        capture("10-Notes")
        touch("account")
        touch("导入并保留在本机")
        XCTAssertTrue(element("today.change").waitForExistence(timeout: 8))
        app.terminate()
        open(["-invalidFile"])
        XCTAssertTrue(element("today.change").waitForExistence(timeout: 8))
        capture("11-Restored")
        touch("today.account")
        touch("仅本次查看")
        XCTAssertTrue(app.alerts.firstMatch.waitForExistence(timeout: 8))
        capture("12-Invalid")
        app.alerts.firstMatch.buttons.firstMatch.tap()
        XCTAssertTrue(element("today.change").waitForExistence(timeout: 5))
    }
}

// Only run on a disposable simulator prepared by verify.sh.
final class LinkFlow: XCTestCase {
    @MainActor func testForegroundSync() throws {
        continueAfterFailure = false
        let app = XCUIApplication()
        app.launchArguments = ["-cockpitUITest", "-syncUITest", "-AppleLanguages", "(zh-Hans)", "-AppleLocale", "zh_CN"]
        func button(_ id: String) -> XCUIElement { app.buttons[id].firstMatch }
        func tap(_ id: String, line: UInt = #line) {
            XCTAssertTrue(button(id).waitForExistence(timeout: 8), id, line: line)
            button(id).tap()
        }
        func waitForLabel(_ fragment: String) {
            let predicate = NSPredicate(format: "label CONTAINS %@", fragment)
            let query = app.descendants(matching: .any).matching(predicate)
            XCTAssertTrue(query.firstMatch.waitForExistence(timeout: 18), fragment)
        }
        func disconnect() {
            tap("today.account")
            XCTAssertTrue(button("sync.refresh").waitForExistence(timeout: 8))
            if !button("断开连接").isHittable { app.swipeUp() }
            tap("断开连接")
            tap("断开并清除")
        }
        app.launch()
        if !button("sync.connect").waitForExistence(timeout: 4) { disconnect() }
        tap("sync.connect")
        tap("sync.spaces")
        let remember = app.switches["sync.remember"].firstMatch
        XCTAssertTrue(remember.waitForExistence(timeout: 8))
        remember.coordinate(withNormalizedOffset: CGVector(dx: 0.93, dy: 0.5)).tap()
        XCTAssertEqual(remember.value as? String, "1")
        tap("sync.space")
        XCTAssertTrue(button("ledger.net").waitForExistence(timeout: 10))
        XCTAssertTrue(button("ledger.net").label.contains("••••"))
        tap("amounts")
        waitForLabel("16,847.50")
        waitForLabel("v23")
        let shot = XCTAttachment(screenshot: app.screenshot())
        shot.name = "Sync-AfterCommit"
        shot.lifetime = .keepAlways
        add(shot)
        app.terminate()
        app.launch()
        XCTAssertTrue(button("ledger.net").waitForExistence(timeout: 10))
        XCTAssertTrue(button("ledger.net").label.contains("••••"))
        waitForLabel("实时同步中")
        tap("amounts")
        waitForLabel("16,847.50")
        disconnect()
        XCTAssertTrue(button("sync.connect").waitForExistence(timeout: 8))
        app.terminate()
        app.launch()
        XCTAssertTrue(button("sync.connect").waitForExistence(timeout: 8))
        XCTAssertFalse(button("ledger.net").exists)
    }
}

// Run explicitly with a synthetic M2 server and a fresh, disposable simulator.
// A second process posts a signed FX-only revision after the first screenshot.
final class WealthLive: XCTestCase {
    @MainActor func testOverviewStyle() throws {
        let app = XCUIApplication()
        continueAfterFailure = false
        app.launchArguments = ["-cockpitUITest", "-syncUITest", "-AppleLanguages", "(zh-Hans)", "-AppleLocale", "zh_CN"]
        func tap(_ id: String) {
            let button = app.buttons[id].firstMatch
            XCTAssertTrue(button.waitForExistence(timeout: 15), id)
            button.tap()
        }
        func capture(_ name: String) {
            let image = XCTAttachment(screenshot: app.screenshot())
            image.name = "Wealth-" + name
            image.lifetime = .keepAlways
            add(image)
        }
        app.launch()
        tap("sync.connect")
        tap("sync.spaces")
        tap("sync.space")
        tap("amounts")
        let net = app.buttons["ledger.net"].firstMatch
        XCTAssertTrue(net.waitForExistence(timeout: 12))
        XCTAssertTrue(net.label.contains("104,061.76"))
        XCTAssertTrue(app.buttons["overview.distribution"].waitForExistence(timeout: 10))
        capture("OverviewTop")
        app.swipeUp()
        let detail = app.buttons["overview.attribution"].firstMatch
        XCTAssertTrue(detail.waitForExistence(timeout: 12))
        XCTAssertTrue(detail.label.contains("8,840"))
        XCTAssertTrue(detail.label.contains("−496.40"))
        XCTAssertTrue(detail.label.contains("−293.90"))
        capture("Attribution")
        detail.tap()
        XCTAssertTrue(app.navigationBars["变化归因"].waitForExistence(timeout: 8))
        app.terminate()
    }

    @MainActor func testOnlyFXUpdate() throws {
        let app = XCUIApplication()
        continueAfterFailure = false
        app.launchArguments = ["-cockpitUITest", "-syncUITest", "-AppleLanguages", "(zh-Hans)", "-AppleLocale", "zh_CN"]
        func tap(_ id: String) {
            let button = app.buttons[id].firstMatch
            XCTAssertTrue(button.waitForExistence(timeout: 12), id)
            button.tap()
        }
        func amount(_ text: String, timeout: TimeInterval) {
            let predicate = NSPredicate(format: "label CONTAINS %@", text)
            let result = app.buttons.matching(identifier: "ledger.net").matching(predicate).firstMatch
            XCTAssertTrue(result.waitForExistence(timeout: timeout), text)
        }
        func capture(_ name: String) {
            let image = XCTAttachment(screenshot: app.screenshot())
            image.name = "Wealth-" + name
            image.lifetime = .keepAlways
            add(image)
        }
        app.launch()
        tap("sync.connect")
        tap("sync.spaces")
        tap("sync.space")
        tap("amounts")
        amount("17,160", timeout: 10)
        capture("BeforeFX")
        amount("17,260", timeout: 75)
        capture("AfterFX")
        app.buttons["tab.投资"].tap()
        XCTAssertTrue(app.buttons["现金与融资"].waitForExistence(timeout: 10))
        capture("Investments")
        app.buttons["tab.规划"].tap()
        XCTAssertTrue(app.textFields["预算月份"].waitForExistence(timeout: 10))
        capture("Plan")
        app.buttons["tab.AI"].tap()
        XCTAssertTrue(app.buttons["insight.spending"].waitForExistence(timeout: 10))
        let response = app.staticTexts.matching(NSPredicate(format: "label CONTAINS %@", "模型")).firstMatch
        XCTAssertTrue(response.waitForExistence(timeout: 15))
        capture("AI")
        app.terminate()
    }
}
