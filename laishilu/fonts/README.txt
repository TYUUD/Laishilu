内置字体说明（laishilu/fonts）
================================

这些字体随「来时路」一起分发，界面文字全部用它们渲染（私有加载，不安装到系统）。

文件：
  LaishiluSans-Regular.otf   常规（400）
  LaishiluSans-Medium.otf    中等（500，用于游戏名、部分按钮）
  LaishiluSans-Bold.otf      粗体（700，用于标题、数字）

来源与许可：
  字形来自「思源黑体 / Source Han Sans SC」（Adobe）与「Noto Sans SC」（Google），
  两者同源同设计，均以 SIL Open Font License 1.1 发布，允许自由使用、修改与再分发。
  许可证全文见同目录 OFL.txt。

  其中 Regular 由 Source Han Sans SC Regular 子集化得到；
  Medium / Bold 由 Noto Sans SC 可变字体在 wght=500 / 700 处实例化后子集化得到。
  为避免与系统已安装字体冲突，三个字重统一改名为 "Laishilu Sans"。

子集范围：
  GB2312 全部汉字（6763 字）+ ASCII + 拉丁补充 + 常用标点 / 符号 / 全角字符，约 8000 字。
  界面与软件名/游戏名里极少见的生僻字会由 Windows 自动回退到系统字体显示，不会缺字。

重新生成：
  见 scripts/make_fonts.py（需要 fonttools，仅维护时使用，运行时不需要）。
