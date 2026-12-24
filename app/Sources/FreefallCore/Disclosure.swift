import Foundation

/// What Freefall tells people about the data it sends, and to whom. Pure, so
/// the wording is tested and the same in onboarding, the popover and the
/// menu bar.
public enum Disclosure {
    /// The company that receives data for a brain vendor prefix; nil when
    /// nothing leaves the Mac (a local model, the scripted Demo).
    public static func company(vendor: String) -> String? {
        switch vendor.lowercased() {
        case "openrouter": return "OpenRouter"
        case "openai", "openai-responses", "openai-realtime", "realtime": return "OpenAI"
        case "openai-decisions", "decisions": return "OpenAI"  // the safety check's Decisions API
        case "chatgpt", "codex": return "OpenAI"  // ChatGPT plan: screenshots go to OpenAI through the Codex CLI
        case "anthropic", "claude": return "Anthropic"
        case "gemini", "google", "gemini-live", "gemini-duplex", "gemini-computer-use": return "Google"
        case "deepseek": return "DeepSeek"
        case "dashscope", "qwen", "qwen-omni": return "Alibaba Cloud"
        case "vercel": return "Vercel"
        case "groq": return "Groq"  // speech-to-text
        case "jev", "typesafe": return "TypeSafe"  // the Jev safety check
        default: return nil
        }
    }

    /// The company behind a routed model id (`google/gemini-3.1-flash-lite`
    /// on OpenRouter -> Google); nil when the prefix is unknown.
    public static func modelCompany(_ model: String) -> String? {
        guard let prefix = model.split(separator: "/").first, model.contains("/") else { return nil }
        switch prefix.lowercased() {
        case "google": return "Google"
        case "openai": return "OpenAI"
        case "anthropic": return "Anthropic"
        case "meta-llama", "meta": return "Meta"
        case "mistralai", "mistral": return "Mistral"
        case "qwen": return "Alibaba Cloud"
        case "x-ai", "xai": return "xAI"
        case "deepseek": return "DeepSeek"
        case "moonshotai": return "Moonshot AI"
        case "z-ai": return "Zhipu AI"
        case "amazon": return "Amazon"
        case "microsoft": return "Microsoft"
        case "cohere": return "Cohere"
        default: return nil
        }
    }

    /// The planner's recipient as people read it: "OpenAI", or for a router
    /// that passes the request on, "OpenRouter (Google model)".
    public static func plannerName(provider: String, model: String?) -> String? {
        guard let company = company(vendor: BrainLaunch.provider(named: provider).vendor) else { return nil }
        guard let model, let routed = modelCompany(model), routed != company else { return company }
        return "\(company) (\(routed) model)"
    }

    /// Brain specs that send nothing anywhere: the offline safety checks, the
    /// scripted fakes, push to talk turned off, the loopback Whisper server and
    /// the speech models the brain runs itself (audio/local_speech.py).
    private static let offlineSpecs: Set<String> = [
        "local", "heuristic", "none", "fake", "off", "whisper-local", "parakeet", "canary", "whisper",
    ]
    /// Servers the user runs: named only when their address is not loopback.
    private static let selfHosted: [String: String] = [
        "ollama": "Ollama", "lmstudio": "LM Studio", "vllm": "vLLM", "nemotron": "Nemotron", "openai-compatible": "model",
    ]

    /// Stands in for the speech-to-text of an older brain that reports its
    /// planner and checker but not `stt`: named, since it may leave the Mac.
    public static let unknownSpeechSpec = "unknown-speech-to-text"

    /// What the connected brain reported about where one of its jobs sends
    /// data (`session.created.job_hosts`, the F-14 contract).
    public enum ReportedHost: Equatable, Sendable {
        /// No `job_hosts` at all (an older brain): the address the app
        /// reads itself decides, as before the contract.
        case notReported
        /// `job_hosts` without this job: the brain does not say.
        case unknown
        /// Reported null: this job sends nothing off this Mac.
        case local
        /// The host[:port] the job sends to.
        case host(String)
    }

    /// The report for one job of a connected brain.
    public static func reportedHost(jobHosts: JobHosts?, job: JobHosts.Job) -> ReportedHost {
        guard let jobHosts else { return .notReported }
        switch jobHosts.value(job) {
        case .none: return .unknown
        case .some(.none): return .local
        case .some(.some(let host)): return .host(host)
        }
    }

    /// Who a brain spec sends data to (`session.created.provider`, `decider`
    /// or `stt`): "OpenAI", "OpenRouter (Google model)", "the vLLM server at
    /// gpu-box.lan". nil when it runs on this Mac (an offline check, a speech
    /// model the brain runs, a server at a loopback address). A vendor this
    /// list does not know is named by its own id, never left out.
    /// `baseURL`: a self-hosted vendor's address as the brain reads it.
    /// `reportedHost`: the brain's own report for this job, which wins over
    /// `baseURL` (see `selfHostedRecipient`).
    public static func recipient(spec: String?, baseURL: (String) -> String? = { _ in nil },
                                 reportedHost: ReportedHost = .notReported) -> String? {
        guard let raw = spec?.trimmingCharacters(in: .whitespacesAndNewlines), !raw.isEmpty else { return nil }
        if raw == unknownSpeechSpec { return "an unknown speech-to-text service" }
        let parts = raw.split(separator: ":", maxSplits: 1, omittingEmptySubsequences: false)
        let vendor = parts[0].trimmingCharacters(in: .whitespaces).lowercased()
        let rest = parts.count > 1 ? parts[1].trimmingCharacters(in: .whitespaces) : ""
        if offlineSpecs.contains(vendor) { return nil }
        if vendor == "structured" { return recipient(spec: rest, baseURL: baseURL, reportedHost: reportedHost) }  // structured:<provider spec>
        if vendor == "jev" || vendor == "typesafe", rest.lowercased().hasPrefix("openrouter:") { return "OpenRouter" }
        if let label = selfHosted[vendor] {
            return selfHostedRecipient(vendor: vendor, label: label, model: rest, baseURL: baseURL(vendor), reportedHost: reportedHost)
        }
        guard let company = company(vendor: vendor) else { return vendor }
        if let routed = modelCompany(rest), routed != company { return "\(company) (\(routed) model)" }
        return company
    }

    /// Who receives data while Freefall runs: the planner's company (with the
    /// model's company when a router forwards it), the Live model's (pass it
    /// only while Live is on), and OpenAI when its key is saved
    /// (push-to-talk speech-to-text and the safety check).
    /// `localBaseURL`: where the Local (Ollama) model runs. Only a loopback
    /// address keeps frames on this Mac; any other host is named.
    /// `voiceLocal`: the connected brain reported that speech-to-text runs on
    /// this Mac (`session.created.voice_local`). It refuses Live, so no voice
    /// goes to the Live model's company and it is not named. OpenAI stays
    /// named with its key saved: the safety check still uses it.
    /// `decider`: the brain's safety checker spec (`gemini-decision:...`),
    /// named by its company (`deciderCompany`).
    /// `brainSpecs`: the planner, safety check and speech-to-text the
    /// connected brain reported (`session.created`), named with `recipient`.
    /// A brain the app did not start can use other companies than the app's
    /// settings say (a key in the shell it was started from).
    /// `brainHosts`: the brain's host report for each of `brainSpecs`, in
    /// the same order (`reportedHost(jobHosts:job:)`).
    public static func recipients(provider: String, model: String? = nil, liveProvider: String?, openAIKey: Bool,
                                  localBaseURL: String? = nil, voiceLocal: Bool = false,
                                  decider: String? = nil,
                                  brainSpecs: [String] = [], brainHosts: [ReportedHost]? = nil,
                                  baseURL: (String) -> String? = { _ in nil }) -> [String] {
        var out: [String] = []
        func add(_ name: String?) { if let name, !out.contains(name) { out.append(name) } }
        add(plannerName(provider: provider, model: model))
        if BrainLaunch.provider(named: provider).vendor == "ollama" { add(ollamaRecipient(model: model, baseURL: localBaseURL)) }
        if !voiceLocal, let live = liveProvider, let vendor = live.split(separator: ":").first {
            add(company(vendor: String(vendor)))
        }
        add(deciderCompany(decider))
        if openAIKey { add("OpenAI") }
        for (index, spec) in brainSpecs.enumerated() {
            let reported = brainHosts.flatMap { index < $0.count ? $0[index] : nil } ?? .notReported
            add(recipient(spec: spec, baseURL: baseURL, reportedHost: reported))
        }
        return out
    }

    /// A self-hosted server off this Mac ("the vLLM server at gpu-box.lan");
    /// nil for no address (the brain's default, on this Mac) or a loopback one.
    static func remoteServer(baseURL: String?, label: String) -> String? {
        guard let raw = baseURL?.trimmingCharacters(in: .whitespacesAndNewlines), !raw.isEmpty else { return nil }
        guard let host = URL(string: raw)?.host, !host.isEmpty else { return "the \(label) server at \(raw)" }
        return isLoopback(host: host) ? nil : "the \(label) server at \(host)"
    }

    /// A reported host[:port] named like a base URL's host ("the Ollama
    /// server at gpu-box.lan"); nil for a loopback host (on this Mac).
    static func remoteServer(hostPort: String, label: String) -> String? {
        let host = hostOnly(hostPort)
        guard !host.isEmpty else { return "the \(label) server at \(hostPort)" }
        return isLoopback(host: host) ? nil : "the \(label) server at \(host)"
    }

    /// The host of a host[:port] report: no port, no IPv6 brackets.
    static func hostOnly(_ hostPort: String) -> String {
        let s = hostPort.trimmingCharacters(in: .whitespaces)
        if s.hasPrefix("[") { return s.dropFirst().split(separator: "]").first.map(String.init) ?? "" }
        return s.split(separator: ":").first.map(String.init) ?? s
    }

    /// A self-hosted vendor's recipient; nil when the job stays on this Mac.
    /// The brain's own report (`reportedHost`) wins over the address the app
    /// reads (`baseURL`): a reported host is named as reported (and is part
    /// of what the user consented to, so a changed host asks again), a
    /// reported null keeps the job here even when the config the app reads
    /// names a remote server, and a job the brain does not report is named
    /// as not reported when the app cannot see an address either — never as
    /// local. An Ollama cloud model runs on Ollama's servers whatever the
    /// report says about the server's own address (audit F-11).
    static func selfHostedRecipient(vendor: String, label: String, model: String, baseURL: String?,
                                    reportedHost: ReportedHost) -> String? {
        if vendor == "ollama", ollamaCloud(model) {
            switch reportedHost {
            case .host(let host): return ollamaCloudName(hostPort: host)
            case .local, .unknown: return "Ollama cloud"
            case .notReported: return ollamaCloudName(baseURL: baseURL)
            }
        }
        switch reportedHost {
        case .host(let host): return remoteServer(hostPort: host, label: label)
        case .local: return nil
        case .unknown:
            if let baseURL { return remoteServer(baseURL: baseURL, label: label) }
            return "the \(label) server (address not reported by the brain)"
        case .notReported: return remoteServer(baseURL: baseURL, label: label)
        }
    }

    /// The company a decider (the safety check, `decider` in the brain's
    /// config) sends the proposed action, the task and the newest frame to.
    /// nil for the offline and self-hosted checkers, and for OpenAI Decisions
    /// (the default): it runs only with the OpenAI key, which already names
    /// OpenAI. `structured:<provider>` is named by that provider's company.
    public static func deciderCompany(_ spec: String?) -> String? {
        guard let spec = spec?.trimmingCharacters(in: .whitespacesAndNewlines), !spec.isEmpty else { return nil }
        let parts = spec.split(separator: ":", maxSplits: 1).map(String.init)
        let vendor = parts[0].lowercased()
        let rest = parts.count > 1 ? parts[1] : ""
        switch vendor {
        case "gemini-decision", "gemini": return "Google"  // gemini:gemini-decision-2 too
        case "jev", "typesafe": return rest.hasPrefix("openrouter:") ? "OpenRouter" : "TypeSafe"
        case "structured":
            guard let inner = rest.split(separator: ":").first else { return nil }
            return inner.lowercased() == "openai" ? nil : company(vendor: String(inner))
        default: return nil  // local, heuristic, none, fake, nemotron, openai and its aliases
        }
    }

    /// The decider the brain the app starts will use: FREEFALL_DECIDER,
    /// else the top-level `decider` in the brain's config file. nil when
    /// neither is set (the brain's default, OpenAI Decisions).
    public static func deciderSpec(env: [String: String], configText: String?) -> String? {
        if let v = env["FREEFALL_DECIDER"], !v.isEmpty { return v }
        return configValue(section: "", key: "decider", configText: configText)
    }

    /// One `key = "value"` of the brain's TOML config, in `section` ("" is the
    /// top level); a dotted `section.key` at the top level counts too.
    static func configValue(section wanted: String, key wantedKey: String, configText: String?) -> String? {
        guard let text = configText else { return nil }
        var section = ""
        for raw in text.split(separator: "\n", omittingEmptySubsequences: false) {
            let line = raw.split(separator: "#", maxSplits: 1, omittingEmptySubsequences: false).first.map(String.init) ?? ""
            let t = line.trimmingCharacters(in: .whitespaces)
            if t.hasPrefix("[") { section = t.trimmingCharacters(in: CharacterSet(charactersIn: "[] ")); continue }
            guard let eq = t.firstIndex(of: "=") else { continue }
            let key = t[..<eq].trimmingCharacters(in: .whitespaces).replacingOccurrences(of: "\"", with: "")
            let value = t[t.index(after: eq)...].trimmingCharacters(in: .whitespaces)
                .trimmingCharacters(in: CharacterSet(charactersIn: "\"'"))
            // The inline-table form of a section (`base_urls = { ollama =
            // "…" }`), which the brain's TOML parser accepts like the
            // section and dotted forms (audit F-40).
            if section.isEmpty, !wanted.isEmpty, key == wanted, value.hasPrefix("{") {
                return inlineTableValue(table: value, key: wantedKey)
            }
            let dotted = wanted.isEmpty ? wantedKey : "\(wanted).\(wantedKey)"
            if (section == wanted && key == wantedKey) || (section.isEmpty && key == dotted) {
                return value.isEmpty ? nil : value
            }
        }
        return nil
    }

    /// One value of an inline table (`{ ollama = "http://…", lmstudio =
    /// "…" }`): entries split on commas outside quotes, keys and values
    /// read like the line forms in `configValue`.
    static func inlineTableValue(table: String, key wantedKey: String) -> String? {
        let body = table.trimmingCharacters(in: .whitespaces)
        guard body.hasPrefix("{"), body.hasSuffix("}") else { return nil }
        var entries: [String] = []
        var current = ""
        var quote: Character? = nil
        for ch in body.dropFirst().dropLast() {
            if let q = quote {
                if ch == q { quote = nil }
            } else if ch == "\"" || ch == "'" {
                quote = ch
            } else if ch == "," {
                entries.append(current)
                current = ""
                continue
            }
            current.append(ch)
        }
        entries.append(current)
        for entry in entries {
            guard let eq = entry.firstIndex(of: "=") else { continue }
            let key = entry[..<eq].trimmingCharacters(in: .whitespaces).replacingOccurrences(of: "\"", with: "")
            let value = entry[entry.index(after: eq)...].trimmingCharacters(in: .whitespaces)
                .trimmingCharacters(in: CharacterSet(charactersIn: "\"'"))
            if key == wantedKey { return value.isEmpty ? nil : value }
        }
        return nil
    }

    /// True for localhost and loopback addresses (127.0.0.0/8, ::1), the same
    /// rule the brain uses; any other name may resolve off this Mac.
    public static func isLoopback(host: String) -> Bool {
        let h = host.lowercased().trimmingCharacters(in: CharacterSet(charactersIn: "[]"))
        if h == "localhost" || h == "::1" || h == "0:0:0:0:0:0:0:1" { return true }
        let parts = h.split(separator: ".", omittingEmptySubsequences: false)
        return parts.count == 4 && parts[0] == "127" && parts.allSatisfy { UInt8($0) != nil }
    }

    /// The Local model's server when it is not on this Mac ("the Ollama
    /// server at gpu-box.lan"); nil for the default or a loopback address.
    public static func localServer(baseURL: String?) -> String? {
        remoteServer(baseURL: baseURL, label: "Ollama")
    }

    /// An Ollama model tagged "cloud" or "...-cloud" runs on Ollama's
    /// servers: the local server forwards the screen there (audit F-11;
    /// `_ollama_cloud` in the brain, `ollama_cloud` in the Rust client).
    static func ollamaCloud(_ model: String) -> Bool {
        let m = model.trimmingCharacters(in: .whitespaces).lowercased()
        guard let colon = m.lastIndex(of: ":") else { return false }
        let tag = m[m.index(after: colon)...]
        return !tag.contains("/") && (tag == "cloud" || tag.hasSuffix("-cloud"))
    }

    /// An Ollama cloud model, named with the server it is reached through
    /// when that server is not on this Mac.
    static func ollamaCloudName(baseURL: String?) -> String {
        guard let server = remoteServer(baseURL: baseURL, label: "Ollama") else { return "Ollama cloud" }
        return "Ollama cloud through \(server)"
    }

    /// An Ollama cloud model reached through a reported host[:port], named
    /// like `ollamaCloudName(baseURL:)`.
    static func ollamaCloudName(hostPort: String) -> String {
        guard let server = remoteServer(hostPort: hostPort, label: "Ollama") else { return "Ollama cloud" }
        return "Ollama cloud through \(server)"
    }

    /// The Local (Ollama) model's recipient: a cloud model runs on Ollama's
    /// servers (audit F-11); any other model only on its server, named when
    /// that server is not on this Mac.
    static func ollamaRecipient(model: String?, baseURL: String?) -> String? {
        if let model, ollamaCloud(model) { return ollamaCloudName(baseURL: baseURL) }
        return localServer(baseURL: baseURL)
    }

    /// The Ollama base URL the brain the app starts will use: the
    /// FREEFALL_OLLAMA_BASE_URL variable, else `ollama` under
    /// `[base_urls]` (or `base_urls.ollama`) in the brain's config file.
    public static func ollamaBaseURL(env: [String: String], configText: String?) -> String? {
        baseURL(vendor: "ollama", env: env, configText: configText)
    }

    /// A vendor's base URL as the brain the app starts will read it
    /// (`Config.base_url_unchecked`): FREEFALL_<VENDOR>_BASE_URL, else
    /// `<vendor>` under `[base_urls]` (or `base_urls.<vendor>`) in the config
    /// file. nil when neither is set (the brain's default).
    public static func baseURL(vendor: String, env: [String: String], configText: String?) -> String? {
        let name = "FREEFALL_\(vendor.uppercased().replacingOccurrences(of: "-", with: "_"))_BASE_URL"
        if let v = env[name], !v.isEmpty { return v }
        return configValue(section: "base_urls", key: vendor, configText: configText)
    }

    /// "OpenAI", "OpenAI and Google", "OpenRouter, Google and OpenAI".
    public static func list(_ names: [String]) -> String {
        switch names.count {
        case 0: return ""
        case 1: return names[0]
        default: return names.dropLast().joined(separator: ", ") + " and " + names[names.count - 1]
        }
    }

    /// The first-run screen, shown once before any frame is sent. With
    /// `voiceLocal`, speech becomes text on this Mac and the voice is not sent.
    /// With memory on (the default) it also says what memory sends.
    public static func firstRun(recipients: [String], voiceLocal: Bool = false, memoryOn: Bool = false) -> String {
        guard !recipients.isEmpty else {
            let base = "Freefall reads your screen, your voice and the text of the app you are using on this Mac only, while it is running."
            return memoryOn ? base + " " + memoryLocal : base
        }
        let base = voiceLocal
            ? "Freefall sends your screen and the text of the app you are using to \(list(recipients)), while it is running. Your voice stays on this Mac."
            : "Freefall sends your screen, your voice and the text of the app you are using to \(list(recipients)), while it is running."
        return memoryOn ? base + " " + memorySent : base
    }

    static let voiceStays = "; your voice stays on this Mac"

    /// Push to talk's last speech path (FreefallClient/OnDeviceSpeech.swift),
    /// shown under the first-run text: it sends nothing, so it adds no company.
    public static let onDeviceSpeech =
        "If your speech setting cannot turn a push to talk into text, Apple's speech recognition does it on this Mac. Nothing is sent for that."

    /// Who receives per-app notes: the planner only (they go into its prompt),
    /// named as in `recipients`; for the Local model, its server when that is
    /// not on this Mac. nil: they stay on this Mac.
    public static func notesRecipient(provider: String, model: String?, localBaseURL: String?) -> String? {
        if BrainLaunch.provider(named: provider).vendor == "ollama" { return ollamaRecipient(model: model, baseURL: localBaseURL) }
        return plannerName(provider: provider, model: model)
    }

    /// Per-app notes (Settings > Privacy), in "What leaves your Mac" and the notes section.
    public static func appNotesLine(recipient: String?) -> String {
        guard let recipient else {
            return "Notes for one app stay on this Mac: the model you picked runs here."
        }
        return "Notes for one app go to \(recipient) with requests while that app is the one Freefall works in or the one in front."
    }

    /// Memory (Settings > Privacy), when the model is remote.
    public static let memorySent = "Memory is on: your requests also carry a short list of your recent tasks and stated preferences, kept only on this Mac in ~/.freefall."
    /// Memory with a model on this Mac: nothing leaves it.
    public static let memoryLocal = "Memory is on: your recent tasks and stated preferences stay on this Mac in ~/.freefall."

    /// The first-run screen for the current setup. The Live model's company
    /// is named only while Live is on: with Live off nothing goes to it, so
    /// the Demo model with Live off and no OpenAI key stays on this Mac.
    /// Turning Live on later asks again with it named (`Consent`).
    public static func firstRun(provider: String, model: String?, liveProvider: String, liveOn: Bool,
                                openAIKey: Bool, localBaseURL: String? = nil, voiceLocal: Bool = false,
                                memoryOn: Bool = false, decider: String? = nil) -> String {
        firstRun(recipients: recipients(provider: provider, model: model, liveProvider: liveOn ? liveProvider : nil,
                                        openAIKey: openAIKey, localBaseURL: localBaseURL, voiceLocal: voiceLocal,
                                        decider: decider),
                 voiceLocal: voiceLocal, memoryOn: memoryOn)
    }

    /// What the user agreed to: the set of companies named in the disclosure
    /// they accepted (nil before the first acceptance). Turning Live on or
    /// switching the model can add a company; nothing goes to it until the
    /// user accepts a disclosure that names it.
    public struct Consent: Equatable, Sendable {
        public private(set) var accepted: Set<String>?

        public init(accepted: Set<String>? = nil) { self.accepted = accepted }

        /// Companies in `recipients` not accepted yet (all of them before the
        /// first acceptance), in the order given.
        public func unaccepted(_ recipients: [String]) -> [String] {
            recipients.filter { !(accepted ?? []).contains($0) }
        }

        /// True when the disclosure was accepted once and covers everyone in
        /// `recipients`. An empty list (everything stays on this Mac) still
        /// needs the first acceptance.
        public func covers(_ recipients: [String]) -> Bool {
            accepted != nil && unaccepted(recipients).isEmpty
        }

        /// "I understand": the accepted set grows to include `recipients`.
        public mutating func accept(_ recipients: [String]) {
            accepted = (accepted ?? []).union(recipients)
        }

        /// The stored form (sorted names), nil before the first acceptance.
        public var stored: [String]? { accepted.map { $0.sorted() } }

        /// From UserDefaults. `legacyAccepted` is the old plain flag: an
        /// install that accepted before the set existed agreed to what that
        /// screen named, `legacyRecipients`.
        public static func load(stored: [String]?, legacyAccepted: Bool, legacyRecipients: () -> [String]) -> Consent {
            if let stored { return Consent(accepted: Set(stored)) }
            return legacyAccepted ? Consent(accepted: Set(legacyRecipients())) : Consent()
        }
    }

    /// The extra line when the disclosure is shown again: who is new.
    public static func newRecipientsLine(_ new: [String]) -> String? {
        new.isEmpty ? nil : "New since you last agreed: \(list(new))."
    }

    /// The line under it, next to the Private mode link.
    public static let privateModeHint = "Private mode sends only the windows of one app you pick."

    /// The menu-bar line. While Freefall works on something (a task, push to
    /// talk, Live): "Screen → OpenAI", "Safari → OpenAI, Google". While idle
    /// frames stay with the brain on this Mac until you ask: "Shared with
    /// OpenAI when you ask".
    public static func menuBarTitle(capture: CaptureMode, targetApp: String?, recipients: [String], active: Bool = true) -> String {
        let app = targetApp.flatMap { $0.isEmpty ? nil : $0 }
        if capture == .app && app == nil { return "Private: no app picked" }
        if recipients.isEmpty { return "Stays on this Mac" }
        guard active else { return "Shared with \(list(recipients)) when you ask" }
        return "\(capture == .screen ? "Screen" : app ?? "") → \(recipients.joined(separator: ", "))"
    }

    /// The indicator sentence (tooltip, popover, Settings): what is sent, and
    /// to whom; while idle, that it is shared only when you ask.
    public static func indicator(capture: CaptureMode, targetApp: String?, recipients: [String], active: Bool = true,
                                 voiceLocal: Bool = false) -> String {
        let stays = voiceLocal ? voiceStays : ""
        switch capture {
        case .screen:
            if recipients.isEmpty { return "Your screen, voice and app text stay on this Mac" }
            if voiceLocal {
                return active ? "Sending your screen and app text to \(list(recipients))\(stays)"
                    : "Shared with \(list(recipients)) when you ask: your screen and app text\(stays)"
            }
            return active ? "Sending your screen, voice and app text to \(list(recipients))"
                : "Shared with \(list(recipients)) when you ask: your screen, voice and app text"
        case .app:
            guard let app = targetApp, !app.isEmpty else { return "Private mode: pick an app to share in Settings" }
            if recipients.isEmpty { return "Private: only \(app), and it stays on this Mac" }
            return active ? "Private: sending only \(app) to \(list(recipients))\(stays)"
                : "Private: \(app) only, shared with \(list(recipients)) when you ask\(stays)"
        }
    }
}
