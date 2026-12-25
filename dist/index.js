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

async function copyInstallUrl(url, ownerDocument) {
    const focused = ownerDocument.activeElement;
    const field = ownerDocument.createElement("textarea");
    field.value = url;
    field.readOnly = true;
    field.tabIndex = -1;
    Object.assign(field.style, {
        position: "fixed", top: "0", left: "0", width: "1px", height: "1px", opacity: "0",
    });
    ownerDocument.body.appendChild(field);
    try {
        field.focus({ preventScroll: true });
        field.select();
        if (ownerDocument.execCommand?.("copy")) return;
    } catch {
        // Try the asynchronous clipboard API if Steam's copy command fails.
    } finally {
        field.remove();
        focused?.focus?.({ preventScroll: true });
    }
    await ownerDocument.defaultView.navigator.clipboard.writeText(url);
}

function UpdatePanel({ update, check }) {
    const [checking, setChecking] = SP_REACT.useState(false);
    const [copyStatus, setCopyStatus] = SP_REACT.useState("");
    const installUrl = SP_REACT.useRef(null);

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
            await copyInstallUrl(update.url, installUrl.current?.ownerDocument ?? document);
            setCopyStatus("Install link copied.");
        } catch {
            setCopyStatus("Could not copy the link. Use the URL shown below.");
        }
    }

    const status = update?.error ?? (update?.available
        ? `Version ${update.latest} is available. Installed: ${update.installed}.`
        : update ? `Version ${update.installed} is up to date.` : "Checking for updates…");

    return h(PanelSection, { title: "Update" },
        h(PanelSectionRow, null, h(ButtonItem, { layout: "below", disabled: checking, onClick: refresh },
            checking ? "Checking for updates…" : "Check for updates")),
        h(PanelSectionRow, null, h("div", { role: "status" }, status)),
        update?.available && h(PanelSectionRow, null,
            h(ButtonItem, { layout: "below", onClick: copyLink }, "Copy install URL")),
        update?.available && h(PanelSectionRow, null, h("div", null,
            "Use Install Plugin from URL in Decky Developer settings.",
            h("div", { ref: installUrl, style: { overflowWrap: "anywhere", userSelect: "text" } }, update.url),
            copyStatus && h("div", { role: "status" }, copyStatus)
        ))
    );
}

const listRecordingFolders = callable("list_recording_folders");
const setOutputFolder = callable("set_output_folder");

function RecordingFolderPicker({ initialFolder, home, onSelect, closeModal }) {
    const [path, setPath] = SP_REACT.useState(initialFolder);
    const [directory, setDirectory] = SP_REACT.useState(null);
    const [loading, setLoading] = SP_REACT.useState(true);
    const [saving, setSaving] = SP_REACT.useState(false);
    const [error, showError] = SP_REACT.useState("");
    const list = SP_REACT.useRef(null);

    SP_REACT.useEffect(() => {
        let active = true;
        setLoading(true);
        setDirectory(null);
        showError("");
        listRecordingFolders(path)
            .then(result => {
                if (!active) return;
                if (result.error) showError(result.error);
                else setDirectory(result);
            })
            .catch(() => { if (active) showError("Could not open this folder."); })
            .finally(() => { if (active) setLoading(false); });
        return () => { active = false; };
    }, [path]);

    SP_REACT.useEffect(() => {
        if (!loading) list.current?.querySelector("button")?.focus();
    }, [loading]);

    async function selectFolder() {
        setSaving(true);
        showError("");
        try {
            const result = await setOutputFolder(directory.path);
            if (result.error) showError(result.error);
            else {
                onSelect(result);
                closeModal();
            }
        } catch {
            showError("Could not save the recording folder.");
        } finally {
            setSaving(false);
        }
    }

    const folderButton = (label, target) => h(DFL.DialogButton, {
        key: target === home && label === "Home" ? "home" : target,
        disabled: saving,
        onClick: () => setPath(target),
    }, label);

    return h(DFL.ModalRoot, { closeModal, onCancel: closeModal, bDisableBackgroundDismiss: true },
        h(DFL.DialogBody, null,
            h("div", { style: { overflowWrap: "anywhere", marginBottom: "12px" } }, path),
            loading && h("div", { role: "status" }, "Loading folders…"),
            error && h("div", { role: "status" }, error),
            h(DFL.DialogControlsSection, null,
                h(DFL.Focusable, {
                    ref: list, "flow-children": "column",
                    style: { display: "flex", flexDirection: "column", gap: "4px" },
                },
                    folderButton("Home", home),
                    directory?.parent && folderButton(".. (Parent folder)", directory.parent),
                    ...((directory?.folders ?? []).map(folder => folderButton(folder.name, folder.path)))
                )
            )
        ),
        h(DFL.DialogFooter, null,
            h(DFL.Focusable, { "flow-children": "row", style: { display: "flex", gap: "8px" } },
                h(DFL.DialogButton, { onClick: closeModal }, "Cancel"),
                h(DFL.DialogButton, {
                    disabled: loading || saving || directory?.path !== path,
                    onClick: selectFolder,
                }, saving ? "Saving…" : "Select folder")
            )
        )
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

    function openFolderPicker() {
        let modal;
        const closeModal = () => modal?.Close();
        modal = DFL.showModal(h(RecordingFolderPicker, {
            initialFolder: status.folder,
            home: status.home,
            onSelect: next => {
                revision.current++;
                showStatus(next);
            },
            closeModal,
        }), window, { strTitle: "Select recording folder", fnOnClose: closeModal });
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
            row(h(ButtonItem, { layout: "below", disabled: !status, onClick: openFolderPicker },
                "Select recording folder"), "choose-folder"),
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
