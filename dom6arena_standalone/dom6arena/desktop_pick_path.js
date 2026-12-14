ObjC.import("AppKit");

function run([kind, directory]) {
  const application = $.NSApplication.sharedApplication;
  application.setActivationPolicy($.NSApplicationActivationPolicyAccessory);
  const panel = $.NSOpenPanel.openPanel;
  const titles = {root: "选择 Dominions 6 存档目录", engine: "选择 Dominions 6 游戏程序", output: "选择测试输出目录"};
  panel.title = titles[kind];
  panel.prompt = "选择";
  panel.canChooseDirectories = kind !== "engine";
  panel.canChooseFiles = kind === "engine";
  panel.canCreateDirectories = kind === "output";
  panel.treatsFilePackagesAsDirectories = false;
  panel.allowsMultipleSelection = false;
  panel.showsHiddenFiles = kind === "root";
  panel.directoryURL = $.NSURL.fileURLWithPath(directory);
  application.activateIgnoringOtherApps(true);
  return panel.runModal === $.NSModalResponseOK ? ObjC.unwrap(panel.URL.path) : "";
}
