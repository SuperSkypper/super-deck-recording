const manifest = {"name":"Super Deck Recorder"};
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
const startManualRecording = callable("start_manual_recording");
const setReplayEnabled = callable("set_replay_enabled");
const setReplayDuration = callable("set_replay_duration");
const stopRecording = callable("stop_recording");
const saveRecordingClip = callable("save_recording_clip");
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
const createRecordingFolder = callable("create_recording_folder");

// Icon shapes from the Super Deck Logs folder picker.
function folderIcon(viewBox, path) {
    return ({ size = "1em", style }) => h("svg", {
        viewBox, width: size, height: size, fill: "currentColor", style, "aria-hidden": true,
    }, h("path", { d: path }));
}
const FaHome = folderIcon("0 0 576 512", "M280.37 148.26L96 300.11V464a16 16 0 0 0 16 16l112.06-.29a16 16 0 0 0 15.92-16V368a16 16 0 0 1 16-16h64a16 16 0 0 1 16 16v95.64a16 16 0 0 0 16 16.05L464 480a16 16 0 0 0 16-16V300L295.67 148.26a12.19 12.19 0 0 0-15.3 0zM571.6 251.47L488 182.56V44.05a12 12 0 0 0-12-12h-56a12 12 0 0 0-12 12v72.61L318.47 43a48 48 0 0 0-61 0L4.34 251.47a12 12 0 0 0-1.6 16.9l25.5 31A12 12 0 0 0 45.15 301l235.22-193.74a12.19 12.19 0 0 1 15.3 0L530.9 301a12 12 0 0 0 16.9-1.6l25.5-31a12 12 0 0 0-1.7-16.93z");
const FaFolder = folderIcon("0 0 512 512", "M464 128H272l-64-64H48C21.49 64 0 85.49 0 112v288c0 26.51 21.49 48 48 48h416c26.51 0 48-21.49 48-48V176c0-26.51-21.49-48-48-48z");
const FaChevronLeft = folderIcon("0 0 320 512", "M34.52 239.03L228.87 44.69c9.37-9.37 24.57-9.37 33.94 0l22.67 22.67c9.36 9.36 9.37 24.52.04 33.9L131.49 256l154.02 154.75c9.34 9.38 9.32 24.54-.04 33.9l-22.67 22.67c-9.37 9.37-24.57 9.37-33.94 0L34.52 272.97c-9.37-9.37-9.37-24.57 0-33.94z");

const DirectoryItem = ({ item, onSelect }) => {
    const isParent = item === "..";
    return (h(DFL.DialogButton, { style: {
            width: "100%",
            marginBottom: "4px",
            display: "flex",
            alignItems: "center",
            gap: "10px",
            fontSize: "14px",
            padding: "12px 14px",
        }, onClick: () => onSelect(item) },
        isParent ? h(FaChevronLeft, { size: 14 }) : h(FaFolder, { size: 14 }),
        isParent ? ".. (Parent folder)" : item));
};
const DirectoryPickerModal = ({ startPath, home, closeModal, onSelect }) => {
    const [currentPath, setCurrentPath] = SP_REACT.useState(startPath);
    const [directories, setDirectories] = SP_REACT.useState([]);
    const [parentPath, setParentPath] = SP_REACT.useState(null);
    const [loading, setLoading] = SP_REACT.useState(false);
    const listRef = SP_REACT.useRef(null);
    const [saving, setSaving] = SP_REACT.useState(false);
    const [saveError, setSaveError] = SP_REACT.useState("");
    const [listError, setListError] = SP_REACT.useState("");
    const [newFolderName, setNewFolderName] = SP_REACT.useState(null);
    const nameField = SP_REACT.useRef(null);
    const creating = newFolderName !== null;
    SP_REACT.useEffect(() => {
        setCurrentPath(startPath);
        loadDirectories(startPath);
    }, [startPath]);
    // After loading finishes, focus the first button in the list
    SP_REACT.useEffect(() => {
        if (!loading && !creating && listRef.current) {
            const firstButton = listRef.current.querySelector("button");
            firstButton?.focus();
        }
    }, [loading, creating]);
    SP_REACT.useEffect(() => {
        if (creating) nameField.current?.querySelector("input")?.focus();
    }, [creating]);

    const loadDirectories = async (path) => {
        setSaveError("");
        setListError("");
        setLoading(true);
        try {
            const res = await listRecordingFolders({ path });
            setParentPath(res.parent ?? null);
            setDirectories(res.success ? res.dirs : []);
            if (res.success) setCurrentPath(res.current);
            else setListError(res.error);
        } catch {
            setDirectories([]);
            setParentPath(null);
            setListError("Could not open this folder. Choose another folder.");
        } finally {
            setLoading(false);
        }
    };
    const listItems = parentPath ? ["..", ...directories] : directories;
    const handleSelectItem = (item) => {
        if (saving || creating) return;
        if (item === "..") {
            handleGoUp();
        }
        else {
            const newPath = `${currentPath}${currentPath.endsWith("/") ? "" : "/"}${item}`;
            setCurrentPath(newPath);
            loadDirectories(newPath);
        }
    };
    const handleSelectCurrent = async () => {
        setSaving(true);
        setSaveError("");
        try {
            const result = await setOutputFolder({ path: currentPath });
            if (result.error) {
                setSaveError(result.error);
                return;
            }
            onSelect(result);
            closeModal();
        } catch {
            setSaveError("Could not save the recording folder.");
        } finally {
            setSaving(false);
        }
    };
    const handleGoUp = () => {
        if (parentPath) {
            setCurrentPath(parentPath);
            loadDirectories(parentPath);
        }
    };
    const handleGoHome = () => {
        setCurrentPath(home);
        loadDirectories(home);
    };
    async function handleCreateFolder() {
        setSaveError("");
        if (!creating) {
            setNewFolderName("");
            return;
        }
        setSaving(true);
        try {
            const result = await createRecordingFolder({ parent: currentPath, name: newFolderName });
            if (result.error) {
                setSaveError(result.error);
                return;
            }
            setNewFolderName(null);
            setCurrentPath(result.path);
            await loadDirectories(result.path);
        } catch {
            setSaveError("Could not create the folder.");
        } finally {
            setSaving(false);
        }
    }

    function handleCancel() {
        if (saving) return;
        if (creating) {
            setNewFolderName(null);
            setSaveError("");
        } else {
            closeModal();
        }
    }

    const actionStyle = { minWidth: 0, padding: "8px 12px", fontSize: "13px", whiteSpace: "nowrap" };
    return h(DFL.ModalRoot, { onCancel: handleCancel, closeModal, bDisableBackgroundDismiss: true },
        h(DFL.DialogBody, null,
            h("div", {
                title: currentPath,
                style: {
                    padding: "10px 12px", borderRadius: "4px", overflow: "hidden",
                    textOverflow: "ellipsis", whiteSpace: "nowrap", fontSize: "13px", marginBottom: "12px",
                    background: "var(--gpColor-Grey-7, rgba(255,255,255,0.05))",
                    color: "var(--gpColor-Grey-2, #ccc)",
                },
            }, currentPath),
            h(DFL.DialogControlsSection, null,
                h(DFL.Focusable, { "flow-children": "column" },
                    creating && h("div", { ref: nameField },
                        h(DFL.TextField, {
                            label: "Folder Name", value: newFolderName, disabled: saving,
                            onChange: event => setNewFolderName(event.target.value),
                        })),
                    h("div", { style: { maxHeight: "min(290px, 40vh)", overflowY: "auto", paddingRight: "6px" } },
                        loading ? h("div", { role: "status", style: { textAlign: "center", padding: "40px" } }, "Loading…")
                            : h(DFL.Focusable, {
                                ref: listRef, "flow-children": "column",
                                style: { display: "flex", flexDirection: "column" },
                            },
                                !creating && h(DFL.DialogButton, {
                                    style: {
                                        width: "100%", marginBottom: "4px", display: "flex",
                                        alignItems: "center", gap: "10px", fontSize: "14px", padding: "12px 14px",
                                    },
                                    disabled: saving, onClick: handleGoHome,
                                }, h(FaHome, { size: 14 }), "Home"),
                                ...(!creating ? listItems.map(item => h(DirectoryItem, {
                                    key: item, item, onSelect: handleSelectItem,
                                })) : []),
                                listError
                                    ? h("div", { role: "status", style: { padding: "20px", textAlign: "center" } }, listError)
                                    : !creating && listItems.length === 0 && h("div", {
                                        style: { padding: "20px", color: "var(--gpColor-Grey-3, #aaa)", fontSize: "14px", textAlign: "center" },
                                    }, "No subdirectories found")
                            )
                    )
                )
            ),
            saveError && h("div", { role: "alert" }, saveError)
        ),
        h(DFL.DialogFooter, null,
            h(DFL.Focusable, {
                "flow-children": "row",
                style: { display: "flex", gap: "8px", justifyContent: "flex-end", padding: "0 4px" },
            },
                h(DFL.DialogButton, { onClick: handleCancel, disabled: saving, style: actionStyle }, "Cancel"),
                h(DFL.DialogButton, {
                    onClick: handleSelectCurrent, disabled: loading || saving || creating, style: actionStyle,
                }, "Select"),
                h(DFL.DialogButton, {
                    onClick: handleCreateFolder,
                    disabled: loading || saving || Boolean(listError) || (creating && !newFolderName.trim()),
                    style: actionStyle,
                }, "Create Folder")
            )
        )
    );
};
// Steam's EAppType_Game. Shortcuts, applications, tools and runtimes have other types.
const STEAM_GAME_TYPE = 1;
const GAMES_PER_PAGE = 10;

function getGameEntries(installed, excluded, store) {
    const entries = { ...excluded, ...installed };
    return Object.entries(entries)
        .filter(([id]) => store.GetAppOverviewByAppID(Number(id))?.app_type === STEAM_GAME_TYPE)
        .sort(([, left], [, right]) => left.localeCompare(right));
}

function ExcludedGamesModal({ initialExcluded, onSave, closeModal }) {
    const [entries, setEntries] = SP_REACT.useState(null);
    const [excluded, setGameExclusions] = SP_REACT.useState(initialExcluded);
    const [query, setQuery] = SP_REACT.useState("");
    const [onlyExcluded, setOnlyExcluded] = SP_REACT.useState(false);
    const [page, setPage] = SP_REACT.useState(0);
    const [saving, setSaving] = SP_REACT.useState(false);
    const [error, showError] = SP_REACT.useState("");

    SP_REACT.useEffect(() => {
        let active = true;
        async function load() {
            try {
                const store = globalThis.appStore ?? DFL.findModule?.(
                    candidate => typeof candidate?.GetAppOverviewByAppID === "function",
                );
                if (typeof store?.GetAppOverviewByAppID !== "function") {
                    throw new Error("Steam app data is unavailable.");
                }
                const available = getGameEntries(await getGames(), initialExcluded, store);
                if (active) setEntries(available);
            } catch {
                if (active) {
                    setEntries([]);
                    showError("Could not load Steam games.");
                }
            }
        }
        void load();
        return () => { active = false; };
    }, []);

    async function changeExclusion(id, isExcluded) {
        setSaving(true);
        showError("");
        try {
            const next = await setExcluded(id, isExcluded);
            setGameExclusions(next.excluded);
            onSave(next);
        } catch {
            showError("Could not save the game exclusion.");
        } finally {
            setSaving(false);
        }
    }

    const term = query.trim().toLocaleLowerCase();
    const matches = (entries ?? []).filter(([id, name]) =>
        term ? name.toLocaleLowerCase().includes(term) : !onlyExcluded || id in excluded,
    );
    const pageCount = Math.max(1, Math.ceil(matches.length / GAMES_PER_PAGE));
    const currentPage = Math.min(page, pageCount - 1);
    const visible = matches.slice(currentPage * GAMES_PER_PAGE, (currentPage + 1) * GAMES_PER_PAGE);
    const pageButtonStyle = { minWidth: 0, width: "auto", padding: "6px 12px", fontSize: "12px" };

    return h(DFL.ModalRoot, { onCancel: closeModal, closeModal, bDisableBackgroundDismiss: true },
        h(DFL.DialogBody, null,
            h(DFL.DialogControlsSection, null,
                h(DFL.Focusable, { "flow-children": "column" },
                    h(DFL.TextField, {
                        label: "Search Steam Games", value: query,
                        onChange: event => { setQuery(event.target.value); setPage(0); },
                    }),
                    pageCount > 1 && h(DFL.Focusable, {
                        "flow-children": "row",
                        style: {
                            display: "flex", alignItems: "center", justifyContent: "center",
                            gap: "8px", padding: "6px 0",
                        },
                    },
                        h(DFL.DialogButton, {
                            disabled: currentPage === 0, style: pageButtonStyle,
                            onClick: () => setPage(currentPage - 1),
                        }, "Previous Page"),
                        h("div", { role: "status", style: { fontSize: "12px", whiteSpace: "nowrap" } },
                            `Page ${currentPage + 1} of ${pageCount}`),
                        h(DFL.DialogButton, {
                            disabled: currentPage + 1 >= pageCount, style: pageButtonStyle,
                            onClick: () => setPage(currentPage + 1),
                        }, "Next Page")
                    ),
                    h(ToggleField, {
                        label: "Show Excluded Games Only", checked: !term && onlyExcluded,
                        disabled: Boolean(term),
                        onChange: value => { setOnlyExcluded(value); setPage(0); },
                    }),
                    entries === null && h("div", { role: "status" }, "Loading Steam games…"),
                    error && h("div", { role: "alert" }, error),
                    entries !== null && !error && matches.length === 0 &&
                        h("div", { role: "status" }, "No matching Steam games."),
                    ...visible.map(([id, name]) => h(ToggleField, {
                        key: id, label: name, checked: id in excluded, disabled: saving,
                        onChange: value => changeExclusion(id, value),
                    }))
                )
            )
        )
    );
}

const CLIP_DURATIONS = [
    [30, "30 Seconds"], [60, "1 Minute"], [180, "3 Minutes"], [300, "5 Minutes"], [600, "10 Minutes"],
];

const REPLAY_DURATIONS = [
    [30, "30 Seconds"], [60, "1 Minute"], [120, "2 Minutes"], [300, "5 Minutes"], [600, "10 Minutes"],
];

function durationLabel(seconds) {
    const minutes = Math.floor(seconds / 60);
    const remainder = seconds % 60;
    if (!minutes) return `${seconds} Seconds`;
    if (remainder) return `${minutes}m ${remainder}s`;
    return minutes === 1 ? "1 Minute" : `${minutes} Minutes`;
}

function DurationModal({ options, isBufferSetting, onAction, onSave, closeModal }) {
    const [custom, setCustom] = SP_REACT.useState("");
    const [saving, setSaving] = SP_REACT.useState(false);
    const [error, setError] = SP_REACT.useState("");

    async function save(seconds) {
        if (!Number.isSafeInteger(seconds) || seconds < (isBufferSetting ? 2 : 1) ||
            (isBufferSetting && seconds > 600)) {
            setError(isBufferSetting ? "Enter a duration from 2 to 600 seconds." : "Enter a positive duration in seconds.");
            return;
        }
        setSaving(true);
        setError("");
        try {
            const result = await onAction(seconds);
            onSave(result);
            if (result.actionError) setError(result.actionError);
            else closeModal();
        } catch {
            setError(isBufferSetting ? "Could not save the buffer duration." : "Could not save the clip.");
        } finally {
            setSaving(false);
        }
    }

    return h(DFL.ModalRoot, { onCancel: closeModal, closeModal, bDisableBackgroundDismiss: true },
        h(DFL.DialogBody, null,
            h(DFL.DialogControlsSection, null,
                h(DFL.Focusable, { "flow-children": "column", style: { display: "flex", flexDirection: "column", gap: "4px" } },
                    ...options.map(([seconds, label]) => h(DFL.DialogButton, {
                        key: seconds, disabled: saving, onClick: () => save(seconds),
                    }, label)),
                    h(DFL.TextField, {
                        label: "Custom Duration in Seconds", inputMode: "numeric", value: custom, disabled: saving,
                        onChange: event => setCustom(event.target.value),
                    }),
                    h(DFL.DialogButton, {
                        disabled: saving || !custom.trim(),
                        onClick: () => save(/^[0-9]+$/.test(custom.trim()) ? Number(custom.trim()) : NaN),
                    }, isBufferSetting ? "Set Custom Duration" : "Save Custom Clip")
                )
            ),
            saving && h("div", { role: "status" }, isBufferSetting ? "Saving duration…" : "Saving clip…"),
            error && h("div", { role: "alert" }, error)
        )
    );
}

function Content() {
    const [status, showStatus] = SP_REACT.useState(null);
    const [busy, setBusy] = SP_REACT.useState(false);
    const [error, showError] = SP_REACT.useState("");
    const [replayAction, setReplayAction] = SP_REACT.useState(null);
    const [replayActionError, setReplayActionError] = SP_REACT.useState("");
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
            const next = await action();
            showStatus(next);
            if (next.actionError) showError(next.actionError);
        } catch {
            showError("Could not save the recording setting.");
        } finally {
            revision.current++;
            setBusy(false);
        }
    }

    async function changeReplayBuffer(enabled) {
        revision.current++;
        setReplayAction(enabled);
        setReplayActionError("");
        try {
            const next = await setReplayEnabled(enabled);
            showStatus(next);
            if (next.actionError) setReplayActionError(next.actionError);
        } catch {
            setReplayActionError(enabled ? "Could not start the replay buffer." : "Could not stop the replay buffer.");
        } finally {
            revision.current++;
            setReplayAction(null);
        }
    }

    function openFolderPicker() {
        let modal;
        const closeModal = () => modal?.Close();
        modal = DFL.showModal(h(DirectoryPickerModal, {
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

    function openDurationPicker(isBufferSetting) {
        let modal;
        const closeModal = () => modal?.Close();
        modal = DFL.showModal(h(DurationModal, {
            options: isBufferSetting || status?.replayBuffer ? REPLAY_DURATIONS : CLIP_DURATIONS,
            isBufferSetting,
            onAction: isBufferSetting ? setReplayDuration : saveRecordingClip,
            onSave: next => {
                revision.current++;
                showStatus(next);
            },
            closeModal,
        }), window, {
            strTitle: isBufferSetting ? "Replay Buffer Duration" : "Save Clip",
            bHideMainWindowForPopouts: true,
            popupWidth: 500,
            popupHeight: 550,
            fnOnClose: closeModal,
        });
    }

    function openExcludedGames() {
        let modal;
        const closeModal = () => modal?.Close();
        modal = DFL.showModal(h(ExcludedGamesModal, {
            initialExcluded: status.excluded ?? {},
            onSave: next => {
                revision.current++;
                showStatus(next);
            },
            closeModal,
        }), window, {
            strTitle: "Excluded Games",
            bHideMainWindowForPopouts: true,
            popupWidth: 700,
            popupHeight: 650,
            fnOnClose: closeModal,
        });
    }

    const row = (element, key) => h(PanelSectionRow, { key }, element);
    const detail = (message, key) => row(h("div", { style: { overflowWrap: "anywhere" } }, message), key);

    const replaying = status?.replayBuffer ?? false;
    const recording = Boolean(status?.recording && !replaying);
    const saveClipButton = () => row(h(ButtonItem, {
        layout: "below", disabled: busy || status.clipping || status.switching,
        onClick: () => openDurationPicker(false),
    }, "Save Clip"), "save-clip");

    const recordingError = error || status?.captureError;
    const replayError = replayActionError || status?.replayError;
    const replayMessage = replayAction === true ? "Starting replay buffer…" :
        replayAction === false ? "Stopping replay buffer…" : replaying ? status.message : "";

    return h(SP_REACT.Fragment, null,
        h(PanelSection, null,
            row(h(DFL.Focusable, { "flow-children": "column", style: { minWidth: 0 } },
                h(DFL.DialogButton, {
                    disabled: !status, onClick: openFolderPicker, style: { width: "100%" },
                }, "Recording Folder"),
                status?.folder && h("div", {
                    title: status.folder,
                    style: {
                        fontSize: "11px", lineHeight: "1.3", textAlign: "center", marginTop: "4px",
                        overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", maxWidth: "100%",
                    },
                }, status.folder)
            ), "folder-controls")
        ),
        h(PanelSection, { title: "Manual Recording" },
            row(h(DFL.DialogButton, {
                disabled: busy || replayAction !== null || replaying || !status || status.switching || status.legacyInstalled,
                style: recording
                    ? { width: "100%", backgroundColor: "#b32739", color: "#fff" }
                    : { width: "100%" },
                onClick: () => update(recording ? stopRecording : startManualRecording),
            }, recording ? "Stop Record" : "Start Record"), "manual-recording"),
            recording && saveClipButton(),
            !replaying && status?.message && detail(status.message, "status"),
            status?.lastFile && detail("Last Saved · " + status.lastFile, "last"),
            !replaying && status?.lastClip && detail("Last Clip · " + status.lastClip, "last-clip"),
            !replaying && recordingError && detail(recordingError, "error")
        ),
        h(PanelSection, { title: "Auto Recording" },
            row(h(ToggleField, {
                label: "Enabled",
                description: "Starts recording when you open a game and stops when you close it.",
                checked: status?.enabled ?? false,
                disabled: busy || !status,
                onChange: enabled => update(() => setEnabled(enabled)),
            }), "toggle"),
            status?.enabled && row(h(ButtonItem, { layout: "below", onClick: openExcludedGames },
                "Manage Excluded Games"), "manage-exclusions")
        ),
        h(PanelSection, { title: "Replay Buffer" },
            row(h(ToggleField, {
                label: "Enabled",
                checked: replayAction ?? replaying,
                disabled: busy || replayAction !== null || recording || !status || status.legacyInstalled,
                onChange: changeReplayBuffer,
            }), "replay-buffer"),
            row(h(ButtonItem, {
                layout: "below", label: "Replay Buffer Duration", disabled: busy || !status,
                onClick: () => openDurationPicker(true),
            }, status ? durationLabel(status.replayDuration) : "Loading…"), "replay-duration"),
            detail("Keeps recent footage in RAM. Only saved clips go to disk.", "replay-description"),
            replayMessage && detail(replayMessage, "replay-status"),
            replaying && saveClipButton(),
            replaying && status?.lastClip && detail("Last Clip · " + status.lastClip, "last-clip"),
            replayError && detail(replayError, "replay-error")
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
                            title: "Super Deck Recorder",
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
        name: "Super Deck Recorder",
        title: h("div", null, "Super Deck Recorder"),
        icon: h("span", { "aria-hidden": true }, "⏺"),
        content: h(PluginContent),
        onDismount() {
            active = false;
            clearInterval(timer);
            listeners.clear();
        },
    };
}
