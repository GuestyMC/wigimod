// Compile-only surface of WigiDashWidgetFramework (SDK v1, net472).
// WigiDash Manager supplies the real WigiDashWidgetFramework.dll at runtime;
// this stub is only used by build scripts when the Manager is not installed.
using System;
using System.Collections.Generic;
using System.Drawing;
using System.Windows.Controls;

namespace WigiDashWidgetFramework.WidgetUtility
{
    public enum ClickType : int { None, Single, Double, Long, SwipeLeft, SwipeRight, SwipeUp, SwipeDown }
    public enum WidgetError : int { NO_ERROR, SDK_VERSION_NOT_SUPPORTED, MANAGER_LOAD_FAIL, UNDEFINED_ERROR, CUSTOM_ERROR }
    public enum SdkVersion : int { Version_0, Version_1 }

    public class WidgetBaseUnit
    {
        public const int Width = 200;
        public const int Height = 145;
        public const int OffsetX = 4;
        public const int OffsetY = 4;
    }

    public class WidgetSize
    {
        public int Width { get; set; }
        public int Height { get; set; }
        public WidgetSize() { }
        public WidgetSize(int width, int height) { Width = width; Height = height; }
        public Size ToSize()
        {
            return new Size(WidgetBaseUnit.Width * Width + WidgetBaseUnit.OffsetX * (Width - 1),
                            WidgetBaseUnit.Height * Height + WidgetBaseUnit.OffsetY * (Height - 1));
        }
    }
}

namespace WigiDashWidgetFramework
{
    using WigiDashWidgetFramework.WidgetUtility;

    public enum LogLevel { TRACE, DEBUG, INFO, WARN, ERROR, FATAL }

    public class SensorItem
    {
        public Guid Guid;
        public int ReadingType;
        public int SensorId1;
        public int SensorId2;
        public string Source;
        public string Name;
        public string Unit;
        public SensorItem(Guid guid, int reading_type, int sensor_id1, int sensor_id2, string source, string name, string unit)
        {
            Guid = guid; ReadingType = reading_type; SensorId1 = sensor_id1; SensorId2 = sensor_id2;
            Source = source; Name = name; Unit = unit;
        }
    }

    public delegate void SensorUpdatedEventHandler(SensorItem item, double value);
    public delegate void WidgetUpdatedEventHandler(IWidgetInstance widget_instance, WidgetUpdatedEventArgs e);

    public class WidgetUpdatedEventArgs : EventArgs
    {
        public Point Offset { get; set; }
        public Bitmap WidgetBitmap { get; set; }
        public int WaitMax { get; set; }
    }

    public interface IWidgetManager
    {
        event SensorUpdatedEventHandler SensorUpdated;
        bool AddMonitoringItem(SensorItem sensorItem);
        bool RemoveMonitoringItem(SensorItem sensorItem);
        List<SensorItem> GetSensorList();
        void WriteLogMessage(IWidgetInstance widgetInstance, LogLevel logLevel, string logMessage, string verboseLogMessage = "");
    }

    public interface IWidgetBase
    {
        Guid Guid { get; }
        string Name { get; }
        string Author { get; }
        string Website { get; }
        string Description { get; }
        Version Version { get; }
        SdkVersion TargetSdk { get; }
        List<WidgetSize> SupportedSizes { get; }
        Bitmap PreviewImage { get; }
    }

    public interface IWidgetObject : IWidgetBase
    {
        IWidgetManager WidgetManager { get; set; }
        Bitmap WidgetThumbnail { get; }
        Bitmap GetWidgetPreview(WidgetSize widgetSize);
        IWidgetInstance CreateWidgetInstance(WidgetSize widgetSize, Guid instanceGuid);
        bool RemoveWidgetInstance(Guid instanceGuid);
        WidgetError Load(string ResourcePath);
        WidgetError Unload();
        string LastErrorMessage { get; set; }
    }

    public interface IWidgetInstance : IDisposable
    {
        IWidgetObject WidgetObject { get; }
        Guid Guid { get; }
        WidgetSize WidgetSize { get; }
        event WidgetUpdatedEventHandler WidgetUpdated;
        void RequestUpdate();
        void ClickEvent(ClickType click_type, int x, int y);
        UserControl GetSettingsControl();
        void EnterSleep();
        void ExitSleep();
    }

    public interface IWidgetInstanceWithRemoval : IWidgetInstance
    {
        void OnRemove();
    }
}
