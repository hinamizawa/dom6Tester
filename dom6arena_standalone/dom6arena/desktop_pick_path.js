ObjC.import("AppKit");

function run([kind, directory]) {
  const application = $.NSApplication.sharedApplication;
  application.setActivationPolicy($.NSApplicationActivationPolicyAccessory);
  const panel = $.NSOpenPanel.openPanel;
  const titles = {root: "选择 Dominions 6 存档目录", engine: "选择 Dominions 6 游戏程序", output: "选择测试输出目录",
    library: "选择回合档案目录", folder: "选择旧版档案目录", destination: "选择独立游戏数据目录"};
  panel.title = kind === "turns" ? "追加历史回合文件" : kind === "turn" ? "选择历史回合文件" : titles[kind];
  panel.prompt = "选择";
  panel.canChooseDirectories = !["engine", "turn", "turns"].includes(kind);
  panel.canChooseFiles = !panel.canChooseDirectories;
  panel.canCreateDirectories = ["output", "library", "destination"].includes(kind);
  panel.treatsFilePackagesAsDirectories = false;
  panel.allowsMultipleSelection = kind === "turns";
  panel.showsHiddenFiles = kind === "root";
  panel.directoryURL = $.NSURL.fileURLWithPath(directory);
  application.activateIgnoringOtherApps(true);
  if (panel.runModal !== $.NSModalResponseOK) return "";
  if (kind !== "turns") return ObjC.unwrap(panel.URL.path);
  const paths = [];
  for (let i = 0; i < panel.URLs.count; i++) paths.push(ObjC.unwrap(panel.URLs.objectAtIndex(i).path));
  return JSON.stringify(paths);
}
