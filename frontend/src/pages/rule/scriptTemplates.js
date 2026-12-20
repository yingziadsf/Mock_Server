/**
 * 规则脚本模板常量：单源供规则编辑器「插入模板」与 ScriptHelp 文档共用。
 * 所有模板基于沙箱内建的 soap / parse 全局对象（默认沙箱策略即可用，无需开启导入）。
 * 模板均为「改这里就能用」风格：★ 标记处即需要按业务修改的位置。
 */

/** 新建脚本规则时的默认示例脚本（useRuleForm 初始化与「插入模板」判空共用） */
export const DEFAULT_SCRIPT_TEMPLATE =
  'def handle(request):\n' +
  '    """入口函数：系统执行脚本后自动调用。\n' +
  '    request 支持 .json() / .method / .path / .query_params / .headers / .body / .client_ip\n' +
  '    注意：request 是对象不是字符串，URL 解码/字符串处理请用 request.body；\n' +
  '    return {...}：没配响应模板时 dict 直接作为 JSON 响应；\n' +
  '    配了响应模板时作为 ${变量名} 的替换值。"""\n' +
  '    user_id = request.json().get("user_id")\n' +
  '    return {\n' +
  '        "user_name": "张三" if user_id == 1 else "普通用户",\n' +
  '        "order_count": 42 if user_id == 1 else 0,\n' +
  '        "is_active": True,\n' +
  '    }\n';

const JSON_TEMPLATE = `def handle(request):
    """JSON 请求模板：request.json() 直接得到 dict，返回 dict 即 JSON 响应。"""
    data = request.json()          # ★ 改这里：取你的字段
    user_id = data.get("user_id")

    # ★ 改这里：返回要响应的内容（dict 会自动变成 JSON 响应）
    return {
        "code": 0,
        "user_name": "张三" if user_id == 1 else "普通用户",
        "is_active": True,
    }
`;

const SOAP_TEMPLATE = `def handle(request, response):
    """SOAP 请求模板：soap.parse 解析报文，soap.response 生成应答。"""
    info = soap.parse(request.body)   # 解析 SOAP（含 Header/Body）
    if not info["ok"]:
        # 报文非法时返回标准 SOAP Fault
        response["body"] = soap.fault("soap:Client", info["error"])
        return {}

    # ★ 改这里：取你的参数
    #   info["method"]  = 接口方法名，如 getUser
    #   info["params"]  = Body 参数 dict，如 {"name": "张三"}
    #   info["header"]  = Header 参数 dict，如 {"sysparm1": "mdm"}
    name = info["params"].get("name", "")

    # ★ 改这里：返回要响应的内容（dict → 自动包成 {方法名}Response 报文）
    response["body"] = soap.response(
        info["method"],
        {"id": "10086", "name": name},
        namespace=info["namespace"],
    )
    return {}
`;

const XML_TEMPLATE = `def handle(request, response):
    """通用 XML 请求模板（非 SOAP）：parse.xml 解析任意 XML。"""
    info = parse.xml(request.body)    # {"ok", "root", "data", "error"}
    if not info["ok"]:
        response["body"] = "<error>%s</error>" % info["error"]
        return {}

    # ★ 改这里：取你的参数
    #   info["root"] = 根元素名，如 order
    #   info["data"] = 参数 dict，如 {"id": "1", "item": {"sku": "A"}}
    order_id = info["data"].get("id", "")

    # ★ 改这里：返回要响应的内容（XML 直接拼字符串）
    response["headers"]["Content-Type"] = "application/xml; charset=utf-8"
    response["body"] = (
        "<result><id>%s</id><status>OK</status></result>" % order_id)
    return {}
`;

const FORM_TEMPLATE = `def handle(request):
    """表单请求模板（application/x-www-form-urlencoded，即 a=1&b=2）：
    parse.form 解析表单，返回 dict 即 JSON 响应。"""
    info = parse.form(request.body)   # {"ok", "data", "error"}
    if not info["ok"]:
        return {"code": 1, "msg": info["error"]}

    # ★ 改这里：取你的字段（info["data"] 为 {字段名: 值}）
    username = info["data"].get("username", "")

    # ★ 改这里：返回要响应的内容
    return {"code": 0, "msg": "ok", "username": username}
`;

export const SCRIPT_TEMPLATES = [
  { key: 'json', label: 'JSON 请求', code: JSON_TEMPLATE },
  { key: 'soap', label: 'SOAP 请求', code: SOAP_TEMPLATE },
  { key: 'xml', label: '通用 XML 请求', code: XML_TEMPLATE },
  { key: 'form', label: '表单请求', code: FORM_TEMPLATE },
];
