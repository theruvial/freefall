//! Which hosted services the brain sends the screen, text or audio to, read
//! from its `session.created` (provider, decider, stt), so the client says it
//! at the start of every run, as the Mac app's disclosure does. A brain can
//! use a company because its key is in the shell it was started from; this
//! line is where the user sees that.
//!
//! Same rule as the app (`Disclosure.recipient`): offline checks, push to
//! talk turned off and speech-to-text on this computer send nothing; a
//! self-hosted server (Ollama, LM Studio, vLLM, Nemotron, OpenAI-compatible)
//! is named only when its address is not loopback, except an Ollama cloud
//! model, which is always named. The address the brain reports in
//! `job_hosts` (F-14) wins over this shell's environment; a self-hosted
//! server nobody reports is named as not reported, never as local.
//! Unlike the app, a vendor this list does not know is named by its own
//! id rather than left out.

use std::net::IpAddr;

use crate::protocol::{JobHosts, SessionCreated};

/// Specs that send nothing anywhere, including the speech models the brain
/// runs itself (audio/local_speech.py).
const OFFLINE: &[&str] = &[
    "local",
    "heuristic",
    "none",
    "fake",
    "off",
    "whisper-local",
    "parakeet",
    "canary",
    "whisper",
];

fn company(vendor: &str) -> Option<&'static str> {
    Some(match vendor {
        "openrouter" => "OpenRouter",
        "openai" | "openai-responses" | "openai-realtime" | "realtime" | "openai-decisions" | "decisions"
        | "chatgpt" | "codex" => "OpenAI",
        "anthropic" | "claude" => "Anthropic",
        "gemini" | "google" | "gemini-live" | "gemini-computer-use" => "Google",
        "deepseek" => "DeepSeek",
        "dashscope" | "qwen" | "qwen-omni" => "Alibaba Cloud",
        "vercel" => "Vercel",
        "groq" => "Groq",
        "jev" | "typesafe" => "TypeSafe",
        _ => return None,
    })
}

/// The company behind a routed model id (`google/gemini-3.1-flash-lite`).
fn model_company(model: &str) -> Option<&'static str> {
    let (prefix, _) = model.split_once('/')?;
    Some(match prefix.to_ascii_lowercase().as_str() {
        "google" => "Google",
        "openai" => "OpenAI",
        "anthropic" => "Anthropic",
        "meta-llama" | "meta" => "Meta",
        "mistralai" | "mistral" => "Mistral",
        "qwen" => "Alibaba Cloud",
        "x-ai" | "xai" => "xAI",
        "deepseek" => "DeepSeek",
        "moonshotai" => "Moonshot AI",
        "z-ai" => "Zhipu AI",
        "amazon" => "Amazon",
        "microsoft" => "Microsoft",
        "cohere" => "Cohere",
        _ => return None,
    })
}

fn self_hosted(vendor: &str) -> Option<&'static str> {
    Some(match vendor {
        "ollama" => "Ollama",
        "lmstudio" => "LM Studio",
        "vllm" => "vLLM",
        "nemotron" => "Nemotron",
        "openai-compatible" => "OpenAI-compatible",
        _ => return None,
    })
}

/// An Ollama model tagged "cloud" or "...-cloud" runs on Ollama's servers,
/// whatever address the Ollama server has (`_ollama_cloud` in the brain).
fn ollama_cloud(model: &str) -> bool {
    model.rsplit_once(':').is_some_and(|(_, tag)| {
        let tag = tag.to_ascii_lowercase();
        !tag.contains('/') && (tag == "cloud" || tag.ends_with("-cloud"))
    })
}

/// The host of `url`, without scheme, credentials, port or IPv6 brackets.
fn host(url: &str) -> &str {
    let rest = url.split_once("://").map_or(url, |(_, r)| r);
    let authority = rest.split(['/', '?', '#']).next().unwrap_or("");
    let authority = authority.rsplit_once('@').map_or(authority, |(_, a)| a);
    if let Some(v6) = authority.strip_prefix('[') {
        return v6.split(']').next().unwrap_or("");
    }
    authority.split(':').next().unwrap_or("")
}

fn is_loopback(host: &str) -> bool {
    host.eq_ignore_ascii_case("localhost") || host.parse::<IpAddr>().is_ok_and(|ip| ip.is_loopback())
}

/// Who `spec` sends data to; None when it stays on this computer.
/// `base_url`: a self-hosted vendor's address from this shell's
/// environment (None: not known here). `reported`: what the brain
/// reported for this job in `job_hosts` (F-14) — None: not reported (an
/// older brain, or the brain could not tell); Some(None): the job sends
/// nothing off this computer; Some(Some(host)): the host[:port]
/// actually in use. A report wins over the environment.
pub fn recipient(
    spec: &str,
    base_url: &dyn Fn(&str) -> Option<String>,
    reported: Option<Option<&str>>,
) -> Option<String> {
    let spec = spec.trim();
    if spec.is_empty() {
        return None;
    }
    let (vendor, rest) = spec.split_once(':').unwrap_or((spec, ""));
    let vendor = vendor.trim().to_ascii_lowercase();
    let rest = rest.trim();
    if OFFLINE.contains(&vendor.as_str()) {
        return None;
    }
    if vendor == "structured" {
        return recipient(rest, base_url, reported); // structured:<provider spec>
    }
    // The host the brain reported, when it names one off this computer:
    // shown with the service's name, so it is part of what the user
    // agrees to (a changed host asks again).
    let reported_host = match reported {
        Some(Some(h)) => {
            let h = h.trim();
            (!h.is_empty() && !is_loopback(host(h))).then_some(h)
        }
        _ => None,
    };
    if (vendor == "jev" || vendor == "typesafe") && rest.to_ascii_lowercase().starts_with("openrouter:") {
        return Some(match reported_host {
            Some(h) => format!("OpenRouter at {h}"),
            None => "OpenRouter".into(),
        });
    }
    if (vendor == "ollama" || vendor == "openai-compatible") && ollama_cloud(rest) {
        // An Ollama cloud model sends to Ollama's servers through the
        // daemon on this computer, whichever front door the spec used
        // (the Ollama API or its OpenAI-compatible endpoint).
        let server = match reported {
            Some(Some(h)) => h.trim().to_string(),
            Some(None) => String::new(),
            None => base_url(&vendor).unwrap_or_default(),
        };
        let server = host(server.trim());
        return Some(if server.is_empty() || is_loopback(server) {
            "Ollama cloud".into()
        } else {
            format!("Ollama cloud through the Ollama server at {server}")
        });
    }
    if reported == Some(None) {
        return None; // the brain reports this job sends nothing off this computer
    }
    if let Some(label) = self_hosted(&vendor) {
        return match reported {
            Some(Some(h)) => {
                let h = h.trim();
                if h.is_empty() || is_loopback(host(h)) {
                    None
                } else {
                    Some(format!("the {label} server at {h}"))
                }
            }
            Some(None) => None,
            None => match base_url(&vendor).filter(|u| !u.trim().is_empty()) {
                Some(url) if is_loopback(host(url.trim())) => None,
                Some(url) => Some(format!("the {label} server at {}", host(url.trim()))),
                // No report and no address in this shell: the server is
                // wherever the brain's config puts it, so it is named as
                // not reported, never as local (F-14).
                None => Some(format!("the {label} server (address not reported by the brain)")),
            },
        };
    }
    let name = match company(&vendor) {
        Some(company) => match model_company(rest) {
            Some(routed) if routed != company => format!("{company} ({routed} model)"),
            _ => company.to_string(),
        },
        // Unknown here: say what the brain said.
        None => vendor,
    };
    Some(match reported_host {
        Some(h) => format!("{name} at {h}"),
        None => name,
    })
}

/// The brain itself, when `brain_url` is not on this computer: the screen
/// goes to that machine before any model sees it.
pub fn brain_recipient(brain_url: &str) -> Option<String> {
    let host = host(brain_url.trim());
    (!host.is_empty() && !is_loopback(host)).then(|| format!("the brain at {host}"))
}

/// `FREEFALL_<VENDOR>_BASE_URL` from this environment: what a brain
/// started from the same shell reads first.
pub fn env_base_url(vendor: &str) -> Option<String> {
    // Short lines: the public export renames the prefix, and rustfmt must lay
    // this out the same before and after.
    let upper = vendor.to_ascii_uppercase().replace('-', "_");
    let name = format!("FREEFALL_{upper}_BASE_URL");
    std::env::var(name).ok().filter(|v| !v.is_empty())
}

/// Who receives what: each hosted service with the brain's jobs that send
/// to it, in the order planner, safety check, speech-to-text.
fn recipients_with_jobs(
    created: &SessionCreated,
    base_url: &dyn Fn(&str) -> Option<String>,
) -> Vec<(String, Vec<&'static str>)> {
    // A job the brain did not report (an older brain) may leave the computer:
    // it is named as unknown. Speech-to-text the brain keeps here is not a job.
    let stt = if created.voice_local == Some(true) {
        Some(None)
    } else {
        created.stt.as_deref().map(Some)
    };
    let hosts: Option<&JobHosts> = created.job_hosts.as_ref();
    let job_host = |key: &str| -> Option<Option<&str>> {
        let h = hosts?;
        match key {
            "planner" => h.planner.as_ref().map(|v| v.as_deref()),
            "safety check" => h.safety_check.as_ref().map(|v| v.as_deref()),
            _ => h.speech_to_text.as_ref().map(|v| v.as_deref()),
        }
    };
    let jobs = [
        ("planner", created.provider.as_deref().map(Some)),
        ("safety check", created.decider.as_deref().map(Some)),
        ("speech-to-text", stt),
    ];
    let mut to: Vec<(String, Vec<&'static str>)> = Vec::new();
    for (job, spec) in jobs {
        let reported = job_host(job);
        let name = match spec {
            None => "an unknown service".to_string(),
            Some(spec) => match spec.and_then(|s| recipient(s, base_url, reported)) {
                Some(name) => name,
                None => continue,
            },
        };
        match to.iter_mut().find(|(n, _)| *n == name) {
            Some((_, js)) => js.push(job),
            None => to.push((name, vec![job])),
        }
    }
    to
}

/// The hosted services the brain sends to, as the consent step names them.
/// Empty when everything stays on this computer.
pub fn recipients(created: &SessionCreated, base_url: &dyn Fn(&str) -> Option<String>) -> Vec<String> {
    recipients_with_jobs(created, base_url)
        .into_iter()
        .map(|(name, _)| name)
        .collect()
}

/// One line for the start of a run: who receives what.
pub fn line(created: &SessionCreated, base_url: &dyn Fn(&str) -> Option<String>) -> String {
    let to = recipients_with_jobs(created, base_url);
    if to.is_empty() {
        return "hosted services: none, the brain's planner, safety check and speech-to-text stay on this computer"
            .into();
    }
    let parts: Vec<String> = to.iter().map(|(n, js)| format!("{n} ({})", js.join(", "))).collect();
    format!(
        "hosted services the brain sends screen, text or audio to: {}",
        parts.join("; ")
    )
}

#[cfg(test)]
mod tests {
    use super::*;

    fn none(_: &str) -> Option<String> {
        None
    }

    fn created(provider: &str, decider: &str, stt: &str, voice_local: bool) -> SessionCreated {
        SessionCreated {
            session: "s".into(),
            brain: "freefall/0.2".into(),
            provider: Some(provider.into()),
            decider: Some(decider.into()),
            stt: Some(stt.into()),
            voice_local: Some(voice_local),
            owner_proof: None,
            job_hosts: None,
        }
    }

    #[test]
    fn a_key_in_the_shell_shows_up_as_a_named_company() {
        let c = created(
            "anthropic:claude-sonnet-5",
            "openai:gpt-6-luna",
            "openai:gpt-4o-mini-transcribe",
            false,
        );
        assert_eq!(
            line(&c, &none),
            "hosted services the brain sends screen, text or audio to: Anthropic (planner); \
             OpenAI (safety check, speech-to-text)"
        );
    }

    #[test]
    fn recipients_are_the_companies_the_line_names() {
        let c = created(
            "anthropic:claude-sonnet-5",
            "openai:gpt-6-luna",
            "openai:gpt-4o-mini-transcribe",
            false,
        );
        assert_eq!(recipients(&c, &none), ["Anthropic", "OpenAI"]);
        // A brain that reports the planner's job as local: nothing named.
        let mut local = created("ollama:qwen2.5vl:7b", "local", "off", false);
        local.job_hosts = Some(JobHosts {
            planner: Some(None),
            safety_check: Some(None),
            speech_to_text: Some(None),
        });
        assert!(recipients(&local, &none).is_empty());
    }

    #[test]
    fn an_older_brain_that_does_not_say_is_named_as_unknown() {
        let mut old = created("ollama:qwen2.5vl:7b", "local", "", false);
        old.stt = None;
        old.voice_local = None;
        // F-14: the older brain does not report the planner's server
        // either, so it is named as not reported, never as local.
        assert_eq!(
            line(&old, &none),
            "hosted services the brain sends screen, text or audio to: \
             the Ollama server (address not reported by the brain) (planner); \
             an unknown service (speech-to-text)"
        );
        old.voice_local = Some(true);
        assert_eq!(
            line(&old, &none),
            "hosted services the brain sends screen, text or audio to: \
             the Ollama server (address not reported by the brain) (planner)"
        );
    }

    #[test]
    fn offline_jobs_and_local_voice_are_not_named() {
        // The planner's job is reported local by the brain (F-14).
        let mut c = created("ollama:qwen2.5vl:7b", "local", "openai:gpt-4o-mini-transcribe", true);
        c.job_hosts = Some(JobHosts {
            planner: Some(None),
            safety_check: Some(None),
            speech_to_text: Some(None),
        });
        assert_eq!(
            line(&c, &none),
            "hosted services: none, the brain's planner, safety check and speech-to-text stay on this computer"
        );
        let off = created("openrouter:google/gemini-3.1-flash-lite", "local", "off", false);
        assert_eq!(
            line(&off, &none),
            "hosted services the brain sends screen, text or audio to: OpenRouter (Google model) (planner)"
        );
    }

    #[test]
    fn specs_name_their_company_like_the_app() {
        assert_eq!(recipient("openai:gpt-6-luna", &none, None).as_deref(), Some("OpenAI"));
        assert_eq!(
            recipient("structured:openrouter:google/gemini-2.5-flash", &none, None).as_deref(),
            Some("OpenRouter (Google model)")
        );
        assert_eq!(
            recipient("jev:openrouter:typesafe/jev-1.14", &none, None).as_deref(),
            Some("OpenRouter")
        );
        assert_eq!(recipient("jev", &none, None).as_deref(), Some("TypeSafe"));
        assert_eq!(recipient("groq:whisper-large-v3", &none, None).as_deref(), Some("Groq"));
        assert_eq!(recipient("whisper-local", &none, None), None);
        for local in ["parakeet:v3", "canary:180m-flash", "whisper:small", "off"] {
            assert_eq!(recipient(local, &none, None), None, "{local}");
        }
        assert_eq!(recipient("someco:model", &none, None).as_deref(), Some("someco"));
    }

    #[test]
    fn an_ollama_cloud_model_is_named_even_on_this_computer() {
        let here = |_: &str| Some("http://127.0.0.1:11434/v1".to_string());
        let away = |_: &str| Some("http://gpu.example:11434/v1".to_string());
        let none = |_: &str| None;
        for spec in [
            "ollama:gpt-oss:120b-cloud",
            "ollama:glm-4.6:cloud",
            "structured:ollama:Qwen3:235B-Cloud",
        ] {
            assert_eq!(recipient(spec, &none, None).as_deref(), Some("Ollama cloud"), "{spec}");
            assert_eq!(recipient(spec, &here, None).as_deref(), Some("Ollama cloud"), "{spec}");
            assert_eq!(
                recipient(spec, &away, None).as_deref(),
                Some("Ollama cloud through the Ollama server at gpu.example"),
                "{spec}"
            );
        }
        for spec in [
            "ollama",
            "ollama:llama3:8b",
            "ollama:cloud",
            "ollama:my-cloud",
            "vllm:x:cloud",
        ] {
            assert_eq!(recipient(spec, &here, None), None, "{spec}");
        }
    }

    #[test]
    fn self_hosted_servers_are_named_by_their_address_or_its_absence() {
        let lan = |_: &str| Some("http://gpu-box.lan:8000/v1".to_string());
        let lo = |_: &str| Some("http://127.0.0.1:11434".to_string());
        let v6 = |_: &str| Some("http://[::1]:8000/v1".to_string());
        assert_eq!(recipient("ollama:qwen2.5vl:7b", &lo, None), None);
        assert_eq!(recipient("vllm:x", &v6, None), None);
        assert_eq!(
            recipient("nemotron", &lan, None).as_deref(),
            Some("the Nemotron server at gpu-box.lan")
        );
        // Not reported by the brain and not in this shell's environment:
        // named as not reported, never as local (F-14).
        assert_eq!(
            recipient("nemotron", &none, None).as_deref(),
            Some("the Nemotron server (address not reported by the brain)")
        );
        assert_eq!(
            recipient("openai-compatible:x", &none, None).as_deref(),
            Some("the OpenAI-compatible server (address not reported by the brain)")
        );
    }

    #[test]
    fn a_brain_on_another_machine_is_a_recipient() {
        assert_eq!(
            brain_recipient("ws://gpu-box.lan:8765/v1/session").as_deref(),
            Some("the brain at gpu-box.lan")
        );
        assert_eq!(brain_recipient("ws://127.0.0.1:8765/v1/session"), None);
        assert_eq!(brain_recipient("ws://[::1]:8765/v1/session"), None);
        assert_eq!(brain_recipient("ws://localhost:8765/v1/session"), None);
    }

    #[test]
    fn brain_reported_hosts_are_named_and_local_reports_stay_local() {
        let mut c = created("ollama:qwen2.5vl:7b", "local", "off", false);
        c.job_hosts = Some(JobHosts {
            planner: Some(Some("gpu-box.lan:11434".into())),
            safety_check: Some(None),
            speech_to_text: Some(None),
        });
        // The reported host wins: this shell's environment says nothing.
        assert_eq!(recipients(&c, &none), ["the Ollama server at gpu-box.lan:11434"]);
        c.job_hosts = Some(JobHosts {
            planner: Some(None),
            safety_check: Some(None),
            speech_to_text: Some(None),
        });
        assert!(recipients(&c, &none).is_empty(), "reported local is local");
    }

    #[test]
    fn a_reported_company_host_is_part_of_the_name() {
        let mut c = created("openai:gpt-6-luna", "local", "off", false);
        c.job_hosts = Some(JobHosts {
            planner: Some(Some("proxy.example:8443".into())),
            ..Default::default()
        });
        assert_eq!(recipients(&c, &none), ["OpenAI at proxy.example:8443"]);
    }

    #[test]
    fn an_unreported_self_hosted_server_is_never_called_local() {
        // An older brain (no job_hosts) and no address in this shell.
        let c = created("ollama:qwen2.5vl:7b", "local", "off", false);
        assert_eq!(
            recipients(&c, &none),
            ["the Ollama server (address not reported by the brain)"]
        );
        // The environment still speaks when it knows the address.
        let lan = |_: &str| Some("http://gpu-box.lan:11434/v1".to_string());
        assert_eq!(recipients(&c, &lan), ["the Ollama server at gpu-box.lan"]);
    }

    #[test]
    fn a_reported_loopback_server_is_local_and_a_cloud_tag_still_names_ollama_cloud() {
        let mut c = created("ollama:gpt-oss:120b-cloud", "local", "off", false);
        c.job_hosts = Some(JobHosts {
            planner: Some(Some("127.0.0.1:11434".into())),
            ..Default::default()
        });
        assert_eq!(recipients(&c, &none), ["Ollama cloud"]);
        c.job_hosts = Some(JobHosts {
            planner: Some(Some("gpu.example:11434".into())),
            ..Default::default()
        });
        assert_eq!(
            recipients(&c, &none),
            ["Ollama cloud through the Ollama server at gpu.example"]
        );
        // A plain model through a reported loopback server stays local.
        let mut plain = created("ollama:qwen2.5vl:7b", "local", "off", false);
        plain.job_hosts = Some(JobHosts {
            planner: Some(Some("127.0.0.1:11434".into())),
            ..Default::default()
        });
        assert!(recipients(&plain, &none).is_empty());
    }
}
