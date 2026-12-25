splitclip：把长视频剪成带双语字幕的短视频

怎么用
1. 先把整个压缩包解压出来（右键，全部解压缩），不要在压缩包里直接双击。
   解压后将近 1 GB，放 D 盘或「下载」文件夹都行。桌面如果会同步到 OneDrive，就别放桌面。
2. 打开解压出来的文件夹，双击「双击打开 splitclip」。
   Windows 问要不要运行，点「运行」；如果写着「Windows 已保护你的电脑」，点「更多信息」，再点「仍要运行」。
3. 浏览器会自动打开编辑器。旁边的黑色窗口别关，剪完再关。

第一次打开要等十几秒。Python、ffmpeg 和语音模型都在这个包里，不用另外安装，不用注册，视频也不会上传。

常见情况
- 浏览器没打开：把黑色窗口里 http 开头的整串地址复制到浏览器。
- 想换新版：重新下载，解压到新文件夹，旧文件夹可以删。你剪的项目在「用户文件夹\splitclip」里，不会丢。
- 不想用了：删掉这个文件夹就行，它没有往系统里装东西。
- Windows 说「智能应用控制」拦住了，而且没有运行按钮：右键下载来的压缩包，点「属性」，勾上「解除锁定」，再重新解压一遍。
  还是不行，说明这台电脑只让运行它信任的程序，换一台电脑试试。
- 卡住了：点编辑器右上角的「卡住了？」，把里面的文字发给作者。编辑器打不开的话，到 B 站视频的评论区说一声，
  写上黑色窗口里最后几行字，不用注册 GitHub：https://www.bilibili.com/video/BV18MSYzSEx2/
  有 GitHub 账号的，也可以在这里说：https://github.com/hgcsama-ctrl/splitclip/issues/new?template=stuck.yml

需要 64 位的 Windows 10 或 11，普通的英特尔或 AMD 处理器。


splitclip: turn long videos into short clips with bilingual subtitles

1. Unzip the whole file first (right-click, Extract All).
2. Open the new folder and double-click "双击打开 splitclip", which means "double-click to open". If Windows warns you, choose "More info", then "Run anyway".
3. The editor opens in your browser. Keep the black window open while you work.

Everything is included: nothing to install, no account, and your videos stay on this computer.
To remove it, delete this folder. Your projects are in the "splitclip" folder of your user folder.
If Smart App Control blocks it and shows no button to run it: right-click the downloaded zip, Properties, tick Unblock,
then unzip it again. If that doesn't help, this computer only runs programs it knows, so try another one.
Help: press "Stuck?" in the editor, or go to https://github.com/hgcsama-ctrl/splitclip/issues/new?template=stuck.yml

splitclip is free under the MIT licence. The other programs in this package have their own: see app\NOTICE.txt.
