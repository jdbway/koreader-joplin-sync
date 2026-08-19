-- Loads a KOReader sidecar (metadata.*.lua) as real Lua code and prints it as
-- JSON. Using the actual interpreter -- rather than a regex/grammar port --
-- guarantees the same semantics KOReader itself uses to read the file back
-- (line-continuation strings, escapes, numeric vs string keys, etc).
--
-- Usage: lua5.1 lua_to_json.lua <path/to/metadata.ext.lua>

local path = assert(arg[1], "usage: lua_to_json.lua <path>")

local function encode_string(s)
    local out = { '"' }
    for i = 1, #s do
        local c = s:sub(i, i)
        local b = c:byte()
        if c == '"' then out[#out+1] = '\\"'
        elseif c == '\\' then out[#out+1] = '\\\\'
        elseif c == '\n' then out[#out+1] = '\\n'
        elseif c == '\r' then out[#out+1] = '\\r'
        elseif c == '\t' then out[#out+1] = '\\t'
        elseif b < 0x20 then out[#out+1] = string.format('\\u%04x', b)
        else out[#out+1] = c
        end
    end
    out[#out+1] = '"'
    return table.concat(out)
end

local function is_array(t)
    local n = 0
    for _ in pairs(t) do n = n + 1 end
    for i = 1, n do
        if t[i] == nil then return false end
    end
    return true, n
end

local encode_value

local function encode_table(t)
    local array, n = is_array(t)
    if array then
        if n == 0 then return "[]" end
        local parts = {}
        for i = 1, n do parts[i] = encode_value(t[i]) end
        return "[" .. table.concat(parts, ",") .. "]"
    else
        local parts = {}
        for k, v in pairs(t) do
            local key = encode_string(tostring(k))
            parts[#parts+1] = key .. ":" .. encode_value(v)
        end
        return "{" .. table.concat(parts, ",") .. "}"
    end
end

encode_value = function(v)
    local tv = type(v)
    if tv == "string" then return encode_string(v)
    elseif tv == "number" then
        if v ~= v then return "null" end -- NaN
        return tostring(v)
    elseif tv == "boolean" then return tostring(v)
    elseif tv == "table" then return encode_table(v)
    elseif tv == "nil" then return "null"
    else return "null" -- functions etc, shouldn't appear in data literals
    end
end

local chunk = assert(loadfile(path))
local data = chunk()
io.write(encode_value(data))
io.write("\n")
