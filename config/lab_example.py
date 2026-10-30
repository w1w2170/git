"""中科交换机自动化测试现场参数模板；复制为 lab_local.py。

各字段的必填要求由所选测试专项校验。
"""

# 设备连接参数。
SERIAL_PORT = "COM4"
# 设备实际测试地址；支持接口选择的设备据此自动识别 MMS 或 Debug。
DEVICE_IP = "192.168.2.254"

# 测试电脑网络参数。
# 主源和第二源须已配置在本机网卡上，用于监听或指定报文发送源。
SOURCE_IP = "192.168.2.10"
SECONDARY_SOURCE_IP = "192.168.2.11"
# 广播地址按实际子网填写。
BROADCAST_ADDRESS = "192.168.2.255"

# SNTP 专项参数。
# None 按已登记型号选择；True 验证兼容，False 验证严格关联。
# 未登记型号请显式指定，不影响其他 SNTP 场景执行。
ORIGINATE_COMPATIBLE = None
