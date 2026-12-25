const manifest = {"name":"Super Deck Recording"};
const API_VERSION = 2;
const internalAPIConnection = window.__DECKY_SECRET_INTERNALS_DO_NOT_USE_OR_YOU_WILL_BE_FIRED_deckyLoaderAPIInit;
if (!internalAPIConnection) {
    throw new Error('[@decky/api]: Failed to connect to the loader as as the loader API was not initialized. This is likely a bug in Decky Loader.');
}
let api;
try {
    api = internalAPIConnection.connect(API_VERSION, manifest.name);
}
catch {
    api = internalAPIConnection.connect(1, manifest.name);
    console.warn(`[@decky/api] Requested API version ${API_VERSION} but the running loader only supports version 1. Some features may not work.`);
}
if (api._version != API_VERSION) {
    console.warn(`[@decky/api] Requested API version ${API_VERSION} but the running loader only supports version ${api._version}. Some features may not work.`);
}
const callable = api.callable;
const h = SP_REACT.createElement;
const { ButtonItem, DropdownItem, PanelSection, PanelSectionRow, ToggleField } = DFL;
const getStatus = callable("get_status");
const getGames = callable("get_games");
const setEnabled = callable("set_enabled");
const setExcluded = callable("set_excluded");
const checkForUpdate = callable("check_for_update");
const UPDATE_INTERVAL_MS = 6 * 60 * 60 * 1000;

function UpdatePanel({ update, check }) {
    const [checking, setChecking] = SP_REACT.useState(false);
    const [copyStatus, setCopyStatus] = SP_REACT.useState("");

    async function refresh() {
        setChecking(true);
        setCopyStatus("");
        try {
            await check();
        } finally {
            setChecking(false);
        }
    }

    async function copyLink() {
        try {
            await navigator.clipboard.writeText(update.url);
            setCopyStatus("Install link copied.");
        } catch {
            setCopyStatus("Could not copy the link. Use the URL shown below.");
        }
    }

    const status = update?.error ?? (update?.available
        ? `Version ${update.latest} is available. Installed: ${update.installed}.`
        : update ? `Version ${update.installed} is up to date.` : "Checking for updates…");

    return h(PanelSection, { title: "Update" },
        h(PanelSectionRow, null, h("div", { role: "status" }, status)),
        h(PanelSectionRow, null, h(ButtonItem, { disabled: checking, onClick: refresh },
            checking ? "Checking for updates…" : "Check for updates")),
        update?.available && h(PanelSectionRow, null, h(ButtonItem, { onClick: copyLink }, "Copy install URL")),
        update?.available && h(PanelSectionRow, null, h("div", null,
            "Use Install Plugin from URL in Decky Developer settings.",
            h("div", { style: { overflowWrap: "anywhere", userSelect: "text" } }, update.url),
            copyStatus && h("div", { role: "status" }, copyStatus)
        ))
    );
}

function Content() {
    const [status, showStatus] = SP_REACT.useState(null);
    const [games, showGames] = SP_REACT.useState({});
    const [selected, select] = SP_REACT.useState(undefined);
    const [busy, setBusy] = SP_REACT.useState(false);
    const [error, showError] = SP_REACT.useState("");
    const revision = SP_REACT.useRef(0);

    SP_REACT.useEffect(() => {
        let active = true;
        async function refresh() {
            const requestRevision = revision.current;
            try {
                const next = await getStatus();
                if (active && requestRevision === revision.current) showStatus(next);
            } catch {
                if (active) showError("Could not load recording status.");
            }
        }
        refresh();
        getGames().then(next => {
            if (active) showGames(next);
        }).catch(() => {
            if (active) showError("Could not load installed games.");
        });
        const timer = setInterval(refresh, 1500);
        return () => {
            active = false;
            clearInterval(timer);
        };
    }, []);

    async function update(action) {
        revision.current++;
        setBusy(true);
        showError("");
        try {
            showStatus(await action());
        } catch {
            showError("Could not save the recording setting.");
        } finally {
            revision.current++;
            setBusy(false);
        }
    }

    const excluded = status?.excluded ?? {};
    const options = Object.entries(games)
        .filter(([id]) => !(id in excluded))
        .sort(([, left], [, right]) => left.localeCompare(right))
        .map(([id, label]) => ({ data: id, label }));
    const current = status?.current;
    const addCurrent = current && !(current in excluded);
    const row = (element, key) => h(PanelSectionRow, { key }, element);
    const detail = (message, key) => row(h("div", { style: { overflowWrap: "anywhere" } }, message), key);

    return h(SP_REACT.Fragment, null,
        h(PanelSection, { title: "Recording" },
            row(h(ToggleField, {
                label: "Record games automatically",
                checked: status?.enabled ?? false,
                disabled: busy || !status,
                onChange: enabled => update(() => setEnabled(enabled)),
            }), "toggle"),
            detail(status?.message ?? "Loading…", "status"),
            status?.folder && detail(status.folder, "folder"),
            status?.lastFile && detail("Last saved · " + status.lastFile, "last"),
            error && detail(error, "error")
        ),
        h(PanelSection, { title: "Excluded games" },
            options.length > 0 && row(h(DropdownItem, {
                label: "Installed games",
                rgOptions: options,
                selectedOption: selected,
                strDefaultLabel: "Select a game",
                onChange: option => select(option.data),
            }), "picker"),
            selected && !(selected in excluded) && row(h(ButtonItem, {
                disabled: busy,
                onClick: () => update(() => setExcluded(selected, true)),
            }, "Exclude selected game"), "add"),
            addCurrent && row(h(ButtonItem, {
                disabled: busy,
                onClick: () => update(() => setExcluded(current, true)),
            }, "Exclude running game"), "current"),
            ...Object.entries(excluded).map(([id, name]) => row(h(ButtonItem, {
                label: name,
                disabled: busy,
                onClick: () => update(() => setExcluded(id, false)),
            }, "Remove from exclusions"), id))
        )
    );
}

export default function plugin() {
    let active = true;
    let latestStatus = null;
    let inFlight;
    let notifiedVersion;
    const listeners = new Set();

    function check() {
        if (!inFlight) {
            inFlight = checkForUpdate()
                .catch(() => ({ error: "Could not check for updates." }))
                .then(update => {
                    if (!active) return;
                    latestStatus = update;
                    for (const listener of listeners) listener(update);
                    if (update.available && update.latest !== notifiedVersion) {
                        notifiedVersion = update.latest;
                        api.toaster.toast({
                            title: "Super Deck Recording",
                            body: `Version ${update.latest} is available. Open Update for the install link.`,
                        });
                    }
                })
                .finally(() => { inFlight = null; });
        }
        return inFlight;
    }

    function PluginContent() {
        const [update, setUpdate] = SP_REACT.useState(latestStatus);
        SP_REACT.useEffect(() => {
            listeners.add(setUpdate);
            setUpdate(latestStatus);
            return () => { listeners.delete(setUpdate); };
        }, []);
        return h(SP_REACT.Fragment, null, h(Content), h(UpdatePanel, { update, check }));
    }

    void check();
    const timer = setInterval(check, UPDATE_INTERVAL_MS);
    return {
        name: "Super Deck Recording",
        title: h("div", null, "Super Deck Recording"),
        icon: h("span", { "aria-hidden": true }, "⏺"),
        content: h(PluginContent),
        onDismount() {
            active = false;
            clearInterval(timer);
            listeners.clear();
        },
    };
}
