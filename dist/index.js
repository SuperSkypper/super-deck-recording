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
const { ButtonItem, PanelSection, PanelSectionRow, ToggleField } = DFL;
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
            checking ? "Checking for updates…" : "Check for Updates")),
        h(PanelSectionRow, null, h("div", { role: "status" }, status)),
        update?.available && h(PanelSectionRow, null,
            h(ButtonItem, { layout: "below", onClick: copyLink }, "Copy Install URL")),
        update?.available && h(PanelSectionRow, null, h("div", null,
            "Use Install Plugin from URL in Decky Developer settings.",
            h("div", { ref: installUrl, style: { overflowWrap: "anywhere", userSelect: "text" } }, update.url),
            copyStatus && h("div", { role: "status" }, copyStatus)
        ))
    );
}

const listRecordingFolders = callable("list_recording_folders");
const setOutputFolder = callable("set_output_folder");

// Folder navigation and popup layout follow Super Deck Logs.
const directoryButtonStyle = {
    width: "100%", marginBottom: "4px", display: "flex", alignItems: "center",
    gap: "10px", fontSize: "14px", padding: "12px 14px",
};
const folderActionStyle = { minWidth: 0, width: "120px", padding: "8px 12px", fontSize: "13px" };

function RecordingFolderPicker({ startPath, home, onSelect, closeModal }) {
    const [currentPath, setCurrentPath] = SP_REACT.useState(startPath);
    const [directory, setDirectory] = SP_REACT.useState(null);
    const [loading, setLoading] = SP_REACT.useState(true);
    const [saving, setSaving] = SP_REACT.useState(false);
    const [error, showError] = SP_REACT.useState("");
    const [newName, setNewName] = SP_REACT.useState(null);
    const listRef = SP_REACT.useRef(null);

    SP_REACT.useEffect(() => {
        let active = true;
        setLoading(true);
        setDirectory(null);
        showError("");
        setNewName(null);
        listRecordingFolders(currentPath)
            .then(result => {
                if (active && !result.error) setDirectory(result);
            })
            .catch(() => {
                if (active) showError("Could not list folders.");
            })
            .finally(() => { if (active) setLoading(false); });
        return () => { active = false; };
    }, [currentPath]);

    SP_REACT.useEffect(() => {
        if (!loading) listRef.current?.querySelector("button")?.focus();
    }, [loading]);

    async function handleSelectCurrent() {
        const name = newName?.trim();
        if (newName !== null && (!name || name === "." || name === ".." || /[\x00-\x1f/\\]/.test(name))) {
            showError("Enter a valid folder name.");
            return;
        }

        const path = name ? currentPath.replace(/\/$/, "") + "/" + name : currentPath;
        setSaving(true);
        showError("");
        try {
            const result = await setOutputFolder(path);
            if (result.error) {
                showError(result.error);
                return;
            }
            onSelect(result);
            closeModal();
        } catch {
            showError("Could not save the recording folder.");
        } finally {
            setSaving(false);
        }
    }

    const directoryButton = (key, icon, label, onClick) => h(DFL.DialogButton, {
        key, onClick, disabled: saving, style: directoryButtonStyle,
    }, h("span", { "aria-hidden": "true" }, icon), label);

    return h(DFL.ModalRoot, { onCancel: closeModal, closeModal, bDisableBackgroundDismiss: true },
        h(DFL.DialogBody, null,
            h("div", { style: {
                padding: "10px 12px", borderRadius: "4px", wordBreak: "break-all",
                fontSize: "13px", marginBottom: "12px",
                background: "var(--gpColor-Grey-7, rgba(255,255,255,0.05))",
                color: "var(--gpColor-Grey-2, #ccc)",
            } }, currentPath),
            h(DFL.DialogControlsSection, null,
                loading
                    ? h("div", { role: "status", style: { textAlign: "center", padding: "40px" } }, "Loading folders…")
                    : h(DFL.Focusable, {
                        ref: listRef, "flow-children": "column",
                        style: { display: "flex", flexDirection: "column" },
                    },
                        directoryButton("home", "⌂", "Home", () => setCurrentPath(home)),
                        directory?.parent && directoryButton("parent", "‹", "Parent Folder",
                            () => setCurrentPath(directory.parent)),
                        ...(directory?.folders ?? []).map(folder => directoryButton(
                            folder.path, "📁", folder.name, () => setCurrentPath(folder.path))),
                        directory && directory.folders.length === 0 &&
                            h("div", { style: { padding: "12px" } }, "No subdirectories found."),
                        !directory && h("div", { style: { padding: "12px" } },
                            "This folder could not be opened. Select it to create it if it is missing."),
                        directoryButton("new", "+", "New Folder", () => setNewName("")),
                        newName !== null && h(DFL.TextField, {
                            label: "Folder Name", value: newName, disabled: saving,
                            onChange: event => setNewName(event.target.value),
                        })
                    )
            ),
            error && h("div", { role: "status" }, error),
            h("div", { style: { fontSize: "12px", textAlign: "center", marginTop: "8px" } },
                "Use the D-pad to navigate, A to open or select, and B to cancel.")
        ),
        h(DFL.DialogFooter, null,
            h(DFL.Focusable, {
                "flow-children": "row", style: { display: "flex", gap: "8px", justifyContent: "flex-end" },
            },
                h(DFL.DialogButton, { onClick: closeModal, style: folderActionStyle }, "Cancel"),
                h(DFL.DialogButton, {
                    disabled: loading || saving, onClick: handleSelectCurrent, style: folderActionStyle,
                }, saving ? "Saving…" : "Select Folder")
            )
        )
    );
}

function Content() {
    const [status, showStatus] = SP_REACT.useState(null);
    const [games, showGames] = SP_REACT.useState(null);
    const [gamesError, showGamesError] = SP_REACT.useState("");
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
            if (active) showGamesError("Could not load installed games.");
        });
        const timer = setInterval(refresh, 1500);
        return () => {
            active = false;
            clearInterval(timer);
        };
    }, []);

    async function update(action, showFailure = showError) {
        revision.current++;
        setBusy(true);
        showFailure("");
        try {
            showStatus(await action());
        } catch {
            showFailure("Could not save the recording setting.");
        } finally {
            revision.current++;
            setBusy(false);
        }
    }

    function openFolderPicker() {
        let modal;
        const closeModal = () => modal?.Close();
        modal = DFL.showModal(h(RecordingFolderPicker, {
            startPath: status.folder,
            home: status.home,
            onSelect: next => {
                revision.current++;
                showStatus(next);
            },
            closeModal,
        }), window, {
            strTitle: "Select Recording Folder",
            bHideMainWindowForPopouts: true,
            popupWidth: 700,
            popupHeight: 650,
            fnOnClose: closeModal,
        });
    }

    const excluded = status?.excluded ?? {};
    const current = status?.current;
    const knownGames = { ...(current ? { [current]: `Steam App ${current}` } : {}), ...excluded, ...games };
    const sortedGames = Object.entries(knownGames).sort(([, left], [, right]) => left.localeCompare(right));
    const row = (element, key) => h(PanelSectionRow, { key }, element);
    const detail = (message, key) => row(h("div", { style: { overflowWrap: "anywhere" } }, message), key);

    return h(SP_REACT.Fragment, null,
        h(PanelSection, { title: "Recording" },
            row(h(ToggleField, {
                label: "Record Games Automatically",
                checked: status?.enabled ?? false,
                disabled: busy || !status,
                onChange: enabled => update(() => setEnabled(enabled)),
            }), "toggle"),
            detail(status?.message ?? "Loading…", "status"),
            status?.folder && detail(status.folder, "folder"),
            row(h(ButtonItem, { layout: "below", disabled: !status, onClick: openFolderPicker },
                "Select Recording Folder"), "choose-folder"),
            status?.lastFile && detail("Last Saved · " + status.lastFile, "last"),
            error && detail(error, "error")
        ),
        h(PanelSection, { title: "Excluded Games" },
            detail("Turn on the switch beside a game to exclude it from automatic recording.", "description"),
            gamesError && detail(gamesError, "games-error"),
            !games && !gamesError && detail("Loading installed games…", "games-loading"),
            games && sortedGames.length === 0 && detail("No games found.", "games-empty"),
            ...sortedGames.map(([id, name]) => row(h(ToggleField, {
                label: name,
                checked: id in excluded,
                disabled: busy || !status,
                onChange: isExcluded => update(() => setExcluded(id, isExcluded), showGamesError),
            }), id))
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
