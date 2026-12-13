import Foundation

enum Display {
    static func instant(_ value: String) -> Date? {
        let f = ISO8601DateFormatter()
        f.formatOptions = [.withInternetDateTime, .withFractionalSeconds]
        if let date = f.date(from: value) { return date }
        f.formatOptions = [.withInternetDateTime]
        return f.date(from: value)
    }

    static func timestamp(_ value: String?) -> String {
        guard let value, let date = instant(value) else { return "未知" }
        let f = DateFormatter()
        f.locale = Locale(identifier: "zh_CN")
        f.timeZone = TimeZone(identifier: "Asia/Shanghai")
        f.dateFormat = "yyyy.MM.dd HH:mm"
        return f.string(from: date)
    }

    static func isNumber(_ value: String?) -> Bool {
        guard let value else { return true }
        return value.count <= 192
            && value.range(of: #"^-?[0-9]+(?:\.[0-9]+)?$"#, options: .regularExpression) != nil
    }

    // Preserve the exported strings. Formatting never drives status or valuation.
    static func number(_ value: String?, ratio: Bool = false) -> String {
        guard let value, isNumber(value),
            let amount = Decimal(string: value, locale: Locale(identifier: "en_US_POSIX"))
        else { return "未知" }
        let f = NumberFormatter()
        f.locale = Locale(identifier: "zh_CN")
        f.numberStyle = ratio ? .percent : .decimal
        f.maximumFractionDigits = 2
        f.minimumFractionDigits = 0
        let formatted = f.string(from: amount as NSDecimalNumber) ?? value
        if amount != 0 && formatted.filter({ $0.isNumber }).allSatisfy({ $0 == "0" }) {
            return (amount < 0 ? "−0.01 到 0 之间" : "0 到 0.01 之间") + (ratio ? "（%）" : "")
        }
        return formatted
    }

    static func label(_ key: String) -> String { labels[key] ?? key }
    static let labels = [
        "SZSE": "深市", "SSE": "沪市", "SZ": "深市", "SH": "沪市", "HKEX": "港股", "HK": "港股",
        "known": "持仓已核对", "partial": "部分覆盖", "empty": "已知空仓", "unknown": "未知",
        "usable": "有效", "review": "待复核", "missing": "未覆盖", "supported": "有证据支持",
        "falsified": "已证伪", "challenged": "受挑战", "draft": "草稿", "active_unverified": "待核验",
        "counterexample": "核对重大反例", "assumptions": "检查估值假设", "revalue": "重做情景估值",
        "check_classes": "核对股类与股数", "missing_l1": "补充 L1", "missing_l2": "补充 L2",
        "refresh_margin": "更新安全边际", "refresh_market": "核对行情时点", "refresh_l1": "更新 L1 指标",
        "manual": "处理复核卡", "overdue": "已到复核日", "verify": "核验证据", "verify_financial": "核对财务证据",
        "missing_financial": "补录财务事实", "missing_thesis": "补充持有逻辑",
        "security_pe_basic": "证券基本 PE", "issuer_blended_pe": "集团混合 PE",
        "gross_margin": "毛利率", "cash_after_capex": "经营现金减资本开支", "fcfe": "股权自由现金流",
        "bear": "悲观", "base": "基准", "bull": "乐观", "snapshot_stale": "持仓快照已过期",
        "unsupported_account_coverage": "含未支持的市场或币种", "unverified_account": "账户未核实",
        "snapshot_missing": "缺少账户快照", "unreconciled_account": "账户未对平",
        "unknown_or_retrospective": "历史覆盖不足", "incomplete_marks": "行情或权重不完整",
        "statement_mark_mismatch": "估值与账单市值有差异", "reconstructed_not_reconciled": "重建数量未对账",
        "identity_unverified": "证券身份待核验", "identity_unavailable": "证券身份不可用",
        "material_counterexample_or_review": "有重大反例或复核事项", "material_counterexample": "重大反例",
        "valuation_review_required": "估值待复核", "thesis_review_required": "投资逻辑待复核",
        "primary_thesis_missing": "缺少主逻辑", "different_primary_thesis": "逻辑与估值不一致",
        "no_L2": "没有情景估值", "valuation_missing": "缺少估值", "unresolved_review": "有未完成的复核",
        "market_context_stale": "日历或报价待核对", "new_market_data": "行情已更新",
        "share_counts_changed": "股数出现差异", "share_classes_changed": "股类发生变化",
        "market_evidence_unavailable": "行情证据不可用", "new_financial_data": "财务数据已更新",
        "calendar_changed": "日历已变更", "conflicting_close": "收盘价冲突", "dependency_changed": "引用已变化",
        "evidence_unverified": "证据未核验", "evidence_unavailable": "证据不可用",
        "rejected": "已拒绝", "withdrawn": "已撤回", "unsupported_model": "模型不适用",
    ]
}
