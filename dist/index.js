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
const setAdvancedOption = callable("set_advanced_option");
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
        h(PanelSectionRow, null, h(ButtonItem, { bottomSeparator: "none", layout: "below", disabled: checking, onClick: refresh },
            iconLabel(UpdateIcon, checking ? "Checking for updates…" : "Check for Updates"))),
        h(PanelSectionRow, null, h("div", { role: "status" }, status)),
        update?.available && h(PanelSectionRow, null,
            h(ButtonItem, { bottomSeparator: "none", layout: "below", onClick: copyLink }, iconLabel(LinkIcon, "Copy Install URL"))),
        update?.available && h(PanelSectionRow, null, h("div", null,
            "Use Install Plugin from URL in Decky Developer settings.",
            h("div", { ref: installUrl, style: { overflowWrap: "anywhere", userSelect: "text" } }, update.url),
            copyStatus && h("div", { role: "status" }, copyStatus)
        ))
    );
}

const ADVANCED_DROPDOWNS = {
    resolution: [{ data: 0, label: "Native" }, { data: 720, label: "720p" }, { data: 800, label: "800p" }, { data: 1080, label: "1080p" }],
    fps: [{ data: 30, label: "30 FPS" }, { data: 45, label: "45 FPS" }, { data: 60, label: "60 FPS" }],
    keyframeSeconds: [1, 2, 3, 4].map(value => ({ data: value, label: `${value} Second${value === 1 ? "" : "s"}` })),
    audioBitrate: [96, 128, 160, 192, 256].map(value => ({ data: value, label: `${value} kbps per track` })),
    audioSampleRate: [{ data: 44100, label: "44.1 kHz" }, { data: 48000, label: "48 kHz" }],
};

function AdvancedSettingsModal({ initialAdvanced, loadStatus, saveOption, closeModal }) {
    const [advanced, setAdvanced] = SP_REACT.useState(initialAdvanced ?? null);
    const [loading, setLoading] = SP_REACT.useState(!initialAdvanced);
    const [saving, setSaving] = SP_REACT.useState(false);
    const [error, setError] = SP_REACT.useState("");

    SP_REACT.useEffect(() => {
        if (advanced) return;
        let active = true;
        loadStatus().then(status => {
            if (!active) return;
            if (!status?.advanced) throw new Error("Advanced settings are unavailable.");
            setAdvanced(status.advanced);
        }).catch(() => { if (active) setError("Could not load advanced settings."); })
            .finally(() => { if (active) setLoading(false); });
        return () => { active = false; };
    }, []);

    async function changeOption(key, value) {
        if (!Number.isFinite(value)) { setError("Choose a valid setting value."); return; }
        if (key === "cqp" && (!Number.isInteger(value) || value < 14 || value > 40)) {
            setError("CQP must be an integer from 14 to 40."); return;
        }
        if (key !== "cqp" && !ADVANCED_DROPDOWNS[key]?.some(option => option.data === value)) {
            setError("Choose a supported setting value."); return;
        }
        setSaving(true);
        setError("");
        try {
            const status = await saveOption(key, value);
            if (status?.advanced) setAdvanced(status.advanced);
            if (status?.actionError) setError(status.actionError);
            else if (!status?.advanced) setError("Could not save this setting.");
        } catch {
            setError("Could not save this setting.");
        } finally { setSaving(false); }
    }

    const dropdown = (key, label) => h(DFL.DropdownItem, {
        bottomSeparator: "none",
        label,
        rgOptions: ADVANCED_DROPDOWNS[key],
        selectedOption: advanced?.[key],
        disabled: loading || saving || !advanced,
        onChange: option => changeOption(key, option?.data),
    });

    return h(DFL.ModalRoot, { onCancel: closeModal, closeModal, bDisableBackgroundDismiss: true },
        h("div", { style: { padding: "8px 18px 18px", display: "flex", flexDirection: "column", gap: "8px" } },
            loading && h("div", { role: "status" }, "Loading advanced settings…"),
            advanced && h(DFL.SliderField, {
                bottomSeparator: "none",
                label: `CQP · ${advanced.cqp}`,
                description: "Video quality (14–40). Lower values use more bitrate.",
                value: advanced.cqp,
                min: 14,
                max: 40,
                step: 1,
                disabled: saving,
                onChange: value => changeOption("cqp", Math.round(value)),
            }),
            advanced && dropdown("resolution", "Resolution"),
            advanced && dropdown("fps", "Frame Rate"),
            advanced && dropdown("keyframeSeconds", "Keyframe Interval"),
            advanced && dropdown("audioBitrate", "Audio Bitrate"),
            advanced && dropdown("audioSampleRate", "Audio Sample Rate"),
            saving && h("div", { role: "status" }, "Saving setting…"),
            error && h("div", { role: "alert" }, error),
            h("div", { style: { fontSize: "12px", opacity: 0.8 } }, "Settings apply the next time capture starts.")
        )
    );
}

function AdvancedPanel() {
    function openAdvanced() {
        let modal;
        const closeModal = () => modal?.Close();
        modal = DFL.showModal(h(AdvancedSettingsModal, {
            initialAdvanced: null,
            loadStatus: getStatus,
            saveOption: setAdvancedOption,
            closeModal,
        }), window, {
            strTitle: "Advanced Settings",
            bHideMainWindowForPopouts: true,
            popupWidth: 500,
            popupHeight: 590,
            fnOnClose: closeModal,
        });
    }
    return h(PanelSection, { title: "Advanced" },
        h(PanelSectionRow, null, h(ButtonItem, {
            bottomSeparator: "none", layout: "below", onClick: openAdvanced,
        }, "Advanced Settings"))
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

const RecordIcon = folderIcon("0 0 24 24", "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18Z");
const StopIcon = folderIcon("0 0 24 24", "M5 5h14v14H5z");
const ReplayIcon = folderIcon("0 0 24 24", "M4 4v6h6L7.7 7.7A6 6 0 1 1 6 13H4a8 8 0 1 0 2.3-6.7L4 4Zm7 5v6l5-3z");
const SaveIcon = folderIcon("0 0 24 24", "M11 3h2v9l3.5-3.5 1.4 1.4-5.9 5.9-5.9-5.9 1.4-1.4L11 12V3ZM4 16h2v3h12v-3h2v5H4v-5Z");
const DurationIcon = folderIcon("0 0 24 24", "M12 2a10 10 0 1 0 0 20 10 10 0 0 0 0-20Zm0 2a8 8 0 1 1 0 16 8 8 0 0 1 0-16Zm-1 3h2v5l3 2-1 1.7-4-2.7Z");
const UpdateIcon = folderIcon("0 0 24 24", "M12 4a8 8 0 0 1 5.7 2.3L20 4v6h-6l2.3-2.3A6 6 0 0 0 6 12H4a8 8 0 0 1 8-8Zm8 8a8 8 0 0 1-13.7 5.7L4 20v-6h6l-2.3 2.3A6 6 0 0 0 18 12Z");
const LinkIcon = folderIcon("0 0 24 24", "M9 8H7a4 4 0 0 0 0 8h4v-2H7a2 2 0 0 1 0-4h2Zm6 0v2h2a2 2 0 0 1 0 4h-4v2h4a4 4 0 0 0 0-8Zm-7 3h8v2H8Z");

function iconLabel(Icon, label, role) {
    return h("span", { role, style: { display: "inline-flex", alignItems: "center", gap: "6px" } },
        h(Icon, { size: 15, style: { flexShrink: 0 } }),
        h("span", null, label)
    );
}

const DirectoryItem = ({ item, onSelect, disabled }) => {
    const isParent = item === "..";
    return (h(DFL.DialogButton, { style: {
            width: "100%",
            marginBottom: "4px",
            display: "flex",
            alignItems: "center",
            gap: "10px",
            fontSize: "14px",
            padding: "12px 14px",
        }, disabled, onClick: () => onSelect(item) },
        isParent ? h(FaChevronLeft, { size: 14 }) : h(FaFolder, { size: 14 }),
        isParent ? ".. (Parent folder)" : item));
};
const DirectoryPickerModal = ({ startPath, home, closeModal, onSelect }) => {
    const [currentPath, setCurrentPath] = SP_REACT.useState(startPath);
    const [directories, setDirectories] = SP_REACT.useState([]);
    const [parentPath, setParentPath] = SP_REACT.useState(null);
    const [loading, setLoading] = SP_REACT.useState(true);
    const listRef = SP_REACT.useRef(null);
    const [saving, setSaving] = SP_REACT.useState(false);
    const [saveError, setSaveError] = SP_REACT.useState("");
    const [listError, setListError] = SP_REACT.useState("");
    const [newFolderName, setNewFolderName] = SP_REACT.useState(null);
    const nameField = SP_REACT.useRef(null);
    const creatingFolder = SP_REACT.useRef(false);
    const selecting = SP_REACT.useRef(false);
    const request = SP_REACT.useRef(0);
    const focusChild = SP_REACT.useRef(null);
    const [missing, setMissing] = SP_REACT.useState(false);
    const creating = newFolderName !== null;
    SP_REACT.useEffect(() => {
        setCurrentPath(startPath);
        loadDirectories(startPath);
    }, [startPath]);
    // After loading finishes, focus the first button in the list
    SP_REACT.useEffect(() => {
        if (!loading && !creating && listRef.current) {
            const buttons = listRef.current.querySelectorAll("button");
            const index = directories.indexOf(focusChild.current);
            (index < 0 ? buttons[0] : buttons[index + (parentPath ? 2 : 1)])?.focus();
            focusChild.current = null;
        }
    }, [loading, creating]);
    SP_REACT.useEffect(() => {
        if (creating) nameField.current?.querySelector("input")?.focus();
    }, [creating]);

    const loadDirectories = async (path) => {
        const serial = ++request.current;
        setMissing(false);
        setSaveError("");
        setListError("");
        setLoading(true);
        try {
            const res = await listRecordingFolders({ path });
            if (serial !== request.current) return;
            setMissing(res.missing === true);
            setParentPath(res.parent ?? null);
            setDirectories(res.success ? res.dirs : []);
            if (res.success) setCurrentPath(res.current);
            else setListError(res.error);
        } catch {
            if (serial !== request.current) return;
            setDirectories([]);
            setParentPath(null);
            setListError("Could not open this folder. Choose another folder.");
        } finally {
            if (serial === request.current) setLoading(false);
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
        if (selecting.current || creatingFolder.current || loading || creating || (listError && !missing)) return;
        selecting.current = true;
        setSaving(true);
        setSaveError("");
        try {
            const result = await setOutputFolder({ path: currentPath, create: missing });
            if (result.error) {
                setSaveError(result.error);
                return;
            }
            onSelect(result);
            closeModal();
        } catch {
            setSaveError("Could not save this folder.");
        } finally {
            selecting.current = false;
            setSaving(false);
        }
    };
    const handleGoUp = () => {
        if (parentPath) {
            focusChild.current = currentPath.split("/").pop();
            setCurrentPath(parentPath);
            loadDirectories(parentPath);
        }
    };
    const handleGoHome = () => {
        setCurrentPath(home);
        loadDirectories(home);
    };
    async function handleCreateFolder() {
        if (loading || saving || listError || selecting.current || creatingFolder.current) return;
        setSaveError("");
        if (!creating) {
            setNewFolderName("");
            return;
        }
        const name = newFolderName.trim();
        if (!name) return;
        creatingFolder.current = true;
        setSaving(true);
        try {
            const result = await createRecordingFolder({ parent: currentPath, name });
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
            creatingFolder.current = false;
            setSaving(false);
        }
    }

    function handleCancel() {
        if (saving || selecting.current || creatingFolder.current) return;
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
                    padding: "10px 12px", borderRadius: "4px", overflowWrap: "anywhere", fontSize: "13px", marginBottom: "12px",
                    background: "var(--gpColor-Grey-7, rgba(255,255,255,0.05))",
                    color: "var(--gpColor-Grey-2, #ccc)",
                },
            }, currentPath),
            h(DFL.DialogControlsSection, null,
                h(DFL.Focusable, { "flow-children": "column" },
                    creating && h("div", {
                        ref: nameField,
                        onKeyDownCapture: event => {
                            if (event.key !== "Enter" || event.nativeEvent.isComposing || event.target.tagName !== "INPUT") return;
                            event.preventDefault();
                            event.stopPropagation();
                            if (!event.repeat) void handleCreateFolder();
                        },
                    },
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
                                    key: item, item, disabled: saving, onSelect: handleSelectItem,
                                })) : []),
                                listError
                                    ? h("div", { role: "status", style: { padding: "20px", textAlign: "center" } }, listError)
                                    : !creating && directories.length === 0 && h("div", {
                                        style: { padding: "20px", color: "var(--gpColor-Grey-3, #aaa)", fontSize: "14px", textAlign: "center" },
                                    }, "No subfolders")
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
                h(DFL.DialogButton, {
                    onClick: handleCreateFolder,
                    disabled: loading || saving || Boolean(listError) || (creating && !newFolderName.trim()),
                    style: { ...actionStyle, marginRight: "auto" },
                }, "Create Folder"),
                h(DFL.DialogButton, { onClick: handleCancel, disabled: saving, style: actionStyle }, "Cancel"),
                h(DFL.DialogButton, {
                    onClick: handleSelectCurrent, disabled: loading || saving || creating || (Boolean(listError) && !missing), style: actionStyle,
                }, selecting.current ? "Saving…" : missing ? "Create and Select" : "Select")
            )
        )
    );
};
// Steam's EAppType values for games, library software and non-Steam shortcuts.
const STEAM_GAME_TYPE = 1;
const STEAM_APPLICATION_TYPE = 2;
const STEAM_SHORTCUT_TYPE = 0x40000000;
const GAMES_PER_PAGE = 10;

function getGameEntries(installed, excluded, store) {
    const entries = new Map();
    for (const [id, name] of Object.entries({ ...excluded, ...installed })) {
        const type = store.GetAppOverviewByAppID(Number(id))?.app_type;
        if (type === STEAM_GAME_TYPE || type === STEAM_APPLICATION_TYPE) entries.set(id, name);
    }
    for (const app of store.allApps ?? []) {
        if (app.app_type !== STEAM_SHORTCUT_TYPE || !Number.isSafeInteger(app.appid) || !app.display_name?.trim()) continue;
        entries.set(String(app.appid >>> 0), app.display_name);
    }
    return [...entries].sort(([, left], [, right]) => left.localeCompare(right));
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
                    showError("Could not load Steam games and apps.");
                }
            }
        }
        void load();
        return () => { active = false; };
    }, []);

    async function changeExclusion(id, isExcluded, name) {
        setSaving(true);
        showError("");
        try {
            const next = await setExcluded(id, isExcluded, name);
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
                        label: "Search Games and Apps", value: query,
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
                        bottomSeparator: "none",
                        label: "Show Excluded Games Only", checked: !term && onlyExcluded,
                        disabled: Boolean(term),
                        onChange: value => { setOnlyExcluded(value); setPage(0); },
                    }),
                    entries === null && h("div", { role: "status" }, "Loading Steam games and apps…"),
                    error && h("div", { role: "alert" }, error),
                    entries !== null && !error && matches.length === 0 &&
                        h("div", { role: "status" }, "No matching Steam games or apps."),
                    ...visible.map(([id, name]) => h(ToggleField, {
                        bottomSeparator: "none",
                        key: id, label: name, checked: id in excluded, disabled: saving,
                        onChange: value => changeExclusion(id, value, name),
                    }))
                )
            )
        )
    );
}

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

function ramEstimate(seconds, limits) {
    if (!limits || !Number.isSafeInteger(seconds) || seconds < limits.minSeconds || seconds > limits.maxSeconds) {
        return "";
    }
    const mib = Math.max(limits.minMemoryMiB, Math.floor(seconds * limits.maxMemoryMiB / limits.maxSeconds));
    return `Up to ${mib === 1024 ? "1 GiB" : `${mib} MiB`} RAM`;
}

function DurationModal({ options, limits, onSave, closeModal }) {
    const [custom, setCustom] = SP_REACT.useState("");
    const [saving, setSaving] = SP_REACT.useState(false);
    const [error, setError] = SP_REACT.useState("");

    const minimum = limits?.minSeconds ?? 2;
    const maximum = limits?.maxSeconds ?? 600;
    const customSeconds = /^[0-9]+$/.test(custom.trim()) ? Number(custom.trim()) : NaN;

    function durationRow(label, seconds) {
        const estimate = ramEstimate(seconds, limits);
        return estimate ? h("span", {
            style: { display: "flex", justifyContent: "space-between", alignItems: "center", width: "100%", gap: "8px" },
        }, h("span", null, label),
        h("span", { style: { fontSize: "12px", opacity: 0.8, whiteSpace: "nowrap" } }, estimate)) : label;
    }

    async function save(seconds) {
        if (!Number.isSafeInteger(seconds) || seconds < minimum || seconds > maximum) {
            setError(`Enter a duration from ${minimum} to ${maximum} seconds.`);
            return;
        }
        setSaving(true);
        setError("");
        try {
            const result = await setReplayDuration(seconds);
            onSave(result);
            if (result.actionError) setError(result.actionError);
            else closeModal();
        } catch {
            setError("Could not save the buffer duration.");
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
                    }, durationRow(label, seconds))),
                    h(DFL.TextField, {
                        label: "Custom Duration in Seconds", inputMode: "numeric", value: custom, disabled: saving,
                        onChange: event => setCustom(event.target.value),
                    }),
                    h(DFL.DialogButton, {
                        disabled: saving || !custom.trim(),
                        onClick: () => save(customSeconds),
                    }, durationRow("Set Custom Duration", customSeconds))
                )
            ),
            saving && h("div", { role: "status" }, "Saving duration…"),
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
    const [savingClip, setSavingClip] = SP_REACT.useState(false);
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

    async function update(action, failureMessage = "Could not save the recording setting.") {
        revision.current++;
        setBusy(true);
        showError("");
        try {
            const next = await action();
            showStatus(next);
            if (next.actionError) showError(next.actionError);
            return next;
        } catch {
            showError(failureMessage);
        } finally {
            revision.current++;
            setBusy(false);
        }
    }

    async function toggleManualRecording() {
        if (recording) {
            await update(stopRecording);
            return;
        }
        const next = await update(startManualRecording);
        if (next?.recording && !next.actionError) {
            DFL.Navigation?.CloseSideMenus?.();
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
            setReplayActionError(enabled ? "Could not turn on Replay Clip." : "Could not turn off Replay Clip.");
        } finally {
            revision.current++;
            setReplayAction(null);
        }
    }

    function openFolderPicker() {
        let modal;
        const trigger = document.activeElement;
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
            fnOnClose: () => trigger?.focus?.(),
        });
    }

    async function saveConfiguredClip() {
        setSavingClip(true);
        try {
            await update(() => saveRecordingClip(status.replayDuration), "Could not save the clip.");
        } finally {
            setSavingClip(false);
        }
    }

    function openDurationPicker() {
        let modal;
        const closeModal = () => modal?.Close();
        modal = DFL.showModal(h(DurationModal, {
            options: REPLAY_DURATIONS,
            limits: status?.replayLimits,
            onSave: next => {
                revision.current++;
                showStatus(next);
            },
            closeModal,
        }), window, {
            strTitle: "Clip Duration",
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

    const row = (element, key, style) => h(PanelSectionRow, { key, style }, element);
    const detail = (message, key) => row(h("div", { style: { overflowWrap: "anywhere" } }, message), key);

    const replaying = status?.replayBuffer ?? false;
    const recording = Boolean(status?.recording);
    const recordingError = error || status?.captureError;
    const replayError = replayActionError || status?.replayError;
    const clipButtonLabel = replayAction === false ? "Stopping Replay Clip…" :
        replayAction === true || (replaying && !status.replayReady) ? "Starting Replay Clip…" :
        savingClip || status?.clipping ? "Saving Clip…" : "Save Clip";

    return h(SP_REACT.Fragment, null,
        recording && h("style", null, `
            .sdr-recording-stop:is(.gpfocus, :focus, :hover) {
                outline: 2px solid #fff;
                outline-offset: -3px;
            }
        `),
        h(PanelSection, null,
            row(h(DFL.Focusable, {
                "flow-children": "column",
                style: { display: "flex", flexDirection: "column", gap: "4px", minWidth: 0 },
            },
                h(DFL.DialogButton, {
                    disabled: !status, onClick: openFolderPicker,
                    style: { width: "100%", margin: 0, minHeight: "40px", padding: "5px 10px", lineHeight: "1.2" },
                }, h("span", {
                    style: { display: "flex", flexDirection: "column", alignItems: "center", gap: "2px", minWidth: 0 },
                },
                    iconLabel(FaFolder, "Recording Folder"),
                    status?.folder && h("span", {
                        title: status.folder,
                        style: {
                            fontSize: "11px", lineHeight: "1.2", maxWidth: "100%",
                            overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap",
                        },
                    }, status.folder.length > 36 ? "…" + status.folder.slice(-35) : status.folder)
                )),
                h(DFL.DialogButton, {
                    disabled: busy || replayAction !== null || !status || status.switching || status.legacyInstalled,
                    className: recording ? "sdr-recording-stop" : undefined,
                    style: {
                        width: "100%", margin: 0,
                        ...(recording ? { backgroundColor: "#b32739", color: "#fff" } : {}),
                    },
                    onClick: toggleManualRecording,
                }, iconLabel(recording ? StopIcon : RecordIcon, recording ? "Stop Record" : "Start Record"))
            ), "recording-controls"),
            row(h(ToggleField, {
                bottomSeparator: "none",
                label: iconLabel(ReplayIcon, "Replay Clip"),
                description: "Buffers recent video in RAM.",
                checked: replayAction ?? replaying,
                disabled: busy || replayAction !== null || !status || status.legacyInstalled,
                onChange: changeReplayBuffer,
            }), "replay-buffer", { paddingTop: "8px" }),
            row(h(ButtonItem, {
                bottomSeparator: "none",
                layout: "below", disabled: !replaying || !status?.replayReady || busy || replayAction !== null ||
                    status?.clipping || status?.switching,
                onClick: saveConfiguredClip,
            }, iconLabel(SaveIcon, clipButtonLabel, "status")), "save-clip"),
            row(h(ButtonItem, {
                bottomSeparator: "none",
                layout: "below", disabled: busy || !status,
                onClick: openDurationPicker,
            }, iconLabel(DurationIcon, status ? `Clip Duration · ${durationLabel(status.replayDuration)}` : "Clip Duration")), "replay-duration"),
            status?.legacyInstalled && detail(status.message, "legacy-notice"),
            recordingError && detail(recordingError, "error"),
            replayError && detail(replayError, "replay-error")
        ),
        h(PanelSection, { title: "Auto Recording" },
            row(h(ToggleField, {
                bottomSeparator: "none",
                label: "Enabled",
                description: "Records while a game is open.",
                checked: status?.enabled ?? false,
                disabled: busy || !status,
                onChange: enabled => update(() => setEnabled(enabled)),
            }), "toggle"),
            status?.enabled && row(h(ButtonItem, { bottomSeparator: "none", layout: "below", onClick: openExcludedGames },
                "Excluded Games"), "manage-exclusions")
        )
    );
}

export default function plugin() {
    let active = true;
    let latestStatus = null;
    let inFlight;
    let notifiedVersion;
    const listeners = new Set();
    const incompleteListener = api.addEventListener("recorder_incomplete", message => {
        api.toaster.toast({ title: "Recording incomplete", body: message });
    });
    const savedListener = api.addEventListener("recorder_saved", filename => {
        api.toaster.toast({ title: "Saved", body: filename });
    });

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
        return h(SP_REACT.Fragment, null, h(Content), h(UpdatePanel, { update, check }), h(AdvancedPanel));
    }

    void check();
    const timer = setInterval(check, UPDATE_INTERVAL_MS);
    const title = h("div", null, "Deck Recorder");
    return {
        name: "Super Deck Recorder",
        title,
        titleView: title,
        icon: h(RecordIcon, { size: 22 }),
        content: h(PluginContent),
        onDismount() {
            active = false;
            clearInterval(timer);
            api.removeEventListener("recorder_saved", savedListener);
            api.removeEventListener("recorder_incomplete", incompleteListener);
            listeners.clear();
        },
    };
}
