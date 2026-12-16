' 由平台生成的入口（请勿修改）
Public Module KbeEntry
    <System.STAThread()>
    Public Function Main(ByVal args As String()) As Integer
        Return KbeHost.Run(args, AddressOf KbeTool.Run)
    End Function
End Module
