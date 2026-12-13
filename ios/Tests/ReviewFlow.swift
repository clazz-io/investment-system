import XCTest

// Runs only against the bundled synthetic dataset and an isolated app-support folder.
final class ReviewFlow: XCTestCase {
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
        app.tabBars.buttons["总览"].tap()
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
        touch("valuation.old")
        XCTAssertEqual(element("valuation.old").value as? String, "已展开")
        app.swipeUp()
        for value in ["11 HKD", "0%"] {
            XCTAssertTrue(
                app.descendants(matching: .any).matching(
                    NSPredicate(format: "label CONTAINS %@", value)
                ).firstMatch.waitForExistence(timeout: 5))
        }
        capture("06-Historical")
        app.swipeDown()
        if !element("依据").isHittable { app.swipeDown() }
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
