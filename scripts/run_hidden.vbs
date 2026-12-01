' Run a batch file with no console window (used by the "Market Data" scheduled task).
' Usage: wscript.exe //B //Nologo run_hidden.vbs "C:\path\to\script.cmd"
' ASCII only.
If WScript.Arguments.Count < 1 Then WScript.Quit 1
Set shell = CreateObject("WScript.Shell")
' 0 = hidden window, True = wait so the task shows as running until the batch ends
WScript.Quit shell.Run("cmd.exe /c """ & WScript.Arguments(0) & """", 0, True)
